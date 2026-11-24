import assert from "node:assert/strict";
import test from "node:test";

import {
  CANVAS_WORKSPACE_LIMITS,
  CanvasWorkspaceError,
  fitCanvasViewport,
  canvasIncidentRemoval,
  createCanvasWorkspaceRenderer,
  makeCanvasNode,
  projectCanvasNode
} from "../../src/agent_rocko/ui/canvas-workspace.js";

function note(overrides = {}) {
  return {
    schema_version: 1,
    node_id: "note-1",
    node_kind: "note",
    reference_id: null,
    reference_revision: null,
    label: "Plan",
    annotation: "Exact bounded text",
    x: 12,
    y: 16,
    width: 320,
    height: 180,
    z_index: 0,
    provenance_labels: [],
    permission_labels: [],
    ...overrides
  };
}

test("fit content keeps ordinary nodes visible across laptop and desktop planes without changing geometry", () => {
  const nodes = [note({x:-120,y:80,width:640,height:480}),note({node_id:'second',x:600,y:-30,width:320,height:180})];
  const original = JSON.stringify(nodes);
  for (const [width,height] of [[480,250],[700,400],[1000,720]]) {
    const view=fitCanvasViewport(nodes,width,height);
    for (const n of nodes) {
      assert.ok(n.x*view.zoom+view.x>=23.99);
      assert.ok(n.y*view.zoom+view.y>=23.99);
      assert.ok((n.x+n.width)*view.zoom+view.x<=width-23.99);
      assert.ok((n.y+n.height)*view.zoom+view.y<=height-23.99);
    }
  }
  assert.equal(JSON.stringify(nodes),original);
  assert.deepEqual(fitCanvasViewport([],400,300),{x:24,y:24,zoom:1});
  assert.throws(()=>fitCanvasViewport(nodes,0,300),/too small/);
});

test("visual projection bounds only pathological geometry and reports the bound", () => {
  const ordinary = projectCanvasNode(note());
  assert.deepEqual(ordinary, {
    x: 12,
    y: 16,
    width: 320,
    height: 180,
    clipped: false
  });

  const projected = projectCanvasNode(note({
    x: -1_000_000_000,
    y: 1_000_000_000,
    width: 1,
    height: 1_000_000
  }));
  assert.deepEqual(projected, {
    x: -CANVAS_WORKSPACE_LIMITS.maximumRenderCoordinate,
    y: CANVAS_WORKSPACE_LIMITS.maximumRenderCoordinate,
    width: CANVAS_WORKSPACE_LIMITS.minimumRenderSize,
    height: CANVAS_WORKSPACE_LIMITS.maximumRenderSize,
    clipped: true
  });
});

test("node construction preserves exact supported kinds and reference rules", () => {
  const artifact = makeCanvasNode({
    nodeId: "artifact-1",
    kind: "artifact",
    referenceId: `sha256:${"a".repeat(64)}`,
    label: "Frame",
    annotation: "Selected output",
    x: "14.5",
    y: "22",
    width: "640",
    height: "360",
    zIndex: "3",
    provenanceLabels: ["omni"],
    permissionLabels: ["reviewed"]
  });
  assert.equal(artifact.node_kind, "artifact");
  assert.equal(artifact.reference_revision, null);
  assert.equal(artifact.x, 14.5);
  assert.equal(artifact.z_index, 3);

  const noteNode = makeCanvasNode({ nodeId: "note-2", kind: "note", referenceId: "ignored" });
  assert.equal(noteNode.reference_id, null);
  assert.throws(
    () => makeCanvasNode({ nodeId: "artifact-2", kind: "artifact", referenceId: "file.png" }),
    /sha256 artifact identity/
  );
  assert.throws(
    () => makeCanvasNode({ nodeId: "browser-1", kind: "browser", referenceId: "https://example.com" }),
    /unsupported/
  );
  assert.equal(makeCanvasNode({
    nodeId: "url-1",
    kind: "url",
    referenceId: "https://example.com/path"
  }).reference_id, "https://example.com/path");
  assert.throws(
    () => makeCanvasNode({ nodeId: "url-2", kind: "url", referenceId: "file:///tmp/page.html" }),
    /HTTP\(S\)/
  );
  assert.throws(
    () => makeCanvasNode({ nodeId: "document-1", kind: "document", referenceId: "bad document id" }),
    /document ID/
  );
});

test("incident preview reports the relationships authority removal will affect", () => {
  const result = canvasIncidentRemoval({
    edges: [
      { edge_id: "edge-z", source_node_id: "note-1", target_node_id: "note-2" },
      { edge_id: "edge-a", source_node_id: "note-3", target_node_id: "note-1" },
      { edge_id: "edge-other", source_node_id: "note-2", target_node_id: "note-3" }
    ],
    groups: [
      { group_id: "group-z", node_ids: ["note-1", "note-2"] },
      { group_id: "group-a", node_ids: ["note-1"] },
      { group_id: "group-other", node_ids: ["note-3"] }
    ]
  }, "note-1");
  assert.deepEqual(result.edgeIds, ["edge-a", "edge-z"]);
  assert.deepEqual(result.groupIds, ["group-a", "group-z"]);
});

test("renderer factory rejects incomplete authorities before mounting", () => {
  assert.throws(() => createCanvasWorkspaceRenderer({}), /panel must be a function/);
  assert.throws(() => createCanvasWorkspaceRenderer({
    panel() {},
    getSelectedCapsuleId() {},
    orchestratorSelector() {},
    makeIdentity() {},
    notify() {},
    reportError() {},
    applicationClient: { invoke() {} },
    workspaceRegistry: { activate() {}, ownResource() {}, suspend() {} },
    canvasClient: {},
    artifactClient: { readDetail() {}, readTextPreview() {}, nativeContentPath() {} }
  }), /canvasClient is incomplete/);
  assert.equal(CanvasWorkspaceError.prototype instanceof Error, true);
});
