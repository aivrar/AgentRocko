import test from "node:test";
import assert from "node:assert/strict";

import {
  buildCapsuleTree,
  canNodeCreateSubAgent,
  childCreationConstraints
} from "../../src/agent_rocko/ui/capsule-tree.js";

test("buildCapsuleTree builds multi-level Master -> Sub -> SubSub -> Worker hierarchy with route inheritance", () => {
  const capsules = [
    { capsule_id: "rocko", capsule_kind: "master_orchestrator", parent_capsule_id: null, status: "active", can_create_children: true, max_descendant_depth: 5, model_route_ref: "model-route:master" },
    { capsule_id: "sub-gh", capsule_kind: "sub_orchestrator", parent_capsule_id: "rocko", status: "active", can_create_children: true, max_descendant_depth: 3, model_route_ref: "model-route:gh-lead" },
    { capsule_id: "subsub-game", capsule_kind: "sub_orchestrator", parent_capsule_id: "sub-gh", status: "active", can_create_children: true, max_descendant_depth: 1, model_route_ref: null },
    { capsule_id: "worker-1", capsule_kind: "worker", parent_capsule_id: "subsub-game", status: "active", can_create_children: false, max_descendant_depth: 0, model_route_ref: null },
    { capsule_id: "worker-old", capsule_kind: "worker", parent_capsule_id: "subsub-game", status: "archived", can_create_children: false, max_descendant_depth: 0, model_route_ref: null }
  ];

  const tree = buildCapsuleTree(capsules);
  assert.equal(tree.length, 1);
  const master = tree[0];
  assert.equal(master.capsule_id, "rocko");
  assert.equal(master.depth, 0);
  assert.equal(master.indentPx, 0);
  assert.equal(master.canCreateSubAgent, true);

  const sub = master.children[0];
  assert.equal(sub.capsule_id, "sub-gh");
  assert.equal(sub.depth, 1);
  assert.equal(sub.indentPx, 16);
  assert.equal(sub.constraints.maxChildDepth, 2);
  assert.deepEqual(sub.constraints.allowedDepths, [0, 1, 2]);

  const subsub = sub.children[0];
  assert.equal(subsub.capsule_id, "subsub-game");
  assert.equal(subsub.depth, 2);
  assert.equal(subsub.indentPx, 32);
  assert.equal(subsub.inheritedModelRouteRef, "model-route:gh-lead");
  assert.equal(subsub.canCreateSubAgent, true);
  assert.equal(subsub.archivedChildrenCount, 1);
  assert.equal(subsub.children.length, 1);

  const worker = subsub.children[0];
  assert.equal(worker.capsule_id, "worker-1");
  assert.equal(worker.depth, 3);
  assert.equal(worker.indentPx, 48);
  assert.equal(worker.inheritedModelRouteRef, "model-route:gh-lead");
  assert.equal(worker.canCreateSubAgent, false);
  assert.equal(canNodeCreateSubAgent(worker.capsule), false);
});

test("buildCapsuleTree safely guards cycles and orphan parents", () => {
  const cyclic = [
    { capsule_id: "a", capsule_kind: "sub_orchestrator", parent_capsule_id: "b", status: "active", can_create_children: true, max_descendant_depth: 1 },
    { capsule_id: "b", capsule_kind: "sub_orchestrator", parent_capsule_id: "a", status: "active", can_create_children: true, max_descendant_depth: 1 },
    { capsule_id: "orphan", capsule_kind: "worker", parent_capsule_id: "missing-parent", status: "active", can_create_children: false, max_descendant_depth: 0 }
  ];
  const tree = buildCapsuleTree(cyclic);
  const ids = [];
  const walk = (nodes) => { for (const n of nodes) { ids.push(n.capsule_id); walk(n.children); } };
  walk(tree);
  assert.deepEqual(ids.sort(), ["a", "b", "orphan"]);

  const constraints = childCreationConstraints({ capsule_id: "sub", status: "active", can_create_children: true, max_descendant_depth: 2 });
  assert.equal(constraints.canEnableDelegation(1), true);
  assert.equal(constraints.canEnableDelegation(0), false);
  assert.equal(constraints.canEnableDelegation(2), false);
});
