// Pure recursive capsule tree builder for multi-level orchestrators:
// Master -> Sub-Orq -> Sub-Sub-Orq -> Workers (cycle-guarded, bounded to depth 32).

export const MAX_CAPSULE_TREE_DEPTH = 32;
export const INDENT_PX_PER_LEVEL = 16;

export function isArchivedCapsule(capsule) {
  return Boolean(capsule && ["archived", "terminated"].includes(capsule.status));
}

export function canNodeCreateSubAgent(capsule) {
  return Boolean(
    capsule
    && !isArchivedCapsule(capsule)
    && capsule.can_create_children === true
    && Number.isInteger(capsule.max_descendant_depth)
    && capsule.max_descendant_depth >= 1
  );
}

export function childCreationConstraints(parentCapsule, inheritedRouteRef = null) {
  const canCreate = canNodeCreateSubAgent(parentCapsule);
  const maxChildDepth = canCreate ? Math.max(0, parentCapsule.max_descendant_depth - 1) : 0;
  const allowedDepths = [];
  for (let d = 0; d <= maxChildDepth; d += 1) allowedDepths.push(d);
  return {
    canCreate,
    parentId: parentCapsule?.capsule_id ?? null,
    maxChildDepth,
    allowedDepths,
    canEnableDelegation: (chosenDepth) => Number.isInteger(chosenDepth) && chosenDepth >= 1 && chosenDepth <= maxChildDepth,
    inheritedModelRouteRef: parentCapsule?.model_route_ref ?? inheritedRouteRef ?? null,
    supportsPrivateToUser: true
  };
}

export function buildCapsuleTree(capsules, { maxDepth = MAX_CAPSULE_TREE_DEPTH, includeArchived = false } = {}) {
  const list = Array.isArray(capsules) ? capsules.filter((c) => c && typeof c.capsule_id === "string") : [];
  const byId = new Map();
  for (const cap of list) byId.set(cap.capsule_id, cap);

  const childrenOf = new Map();
  const roots = [];
  for (const cap of list) {
    const parentId = cap.parent_capsule_id;
    if (!parentId || !byId.has(parentId) || parentId === cap.capsule_id) {
      roots.push(cap);
    } else {
      if (!childrenOf.has(parentId)) childrenOf.set(parentId, []);
      childrenOf.get(parentId).push(cap);
    }
  }

  const sortCaps = (arr) => [...arr].sort((a, b) => {
    const aMaster = a.capsule_kind === "master_orchestrator" ? 0 : 1;
    const bMaster = b.capsule_kind === "master_orchestrator" ? 0 : 1;
    if (aMaster !== bMaster) return aMaster - bMaster;
    return String(a.capsule_id).localeCompare(String(b.capsule_id));
  });

  const visited = new Set();
  const buildNode = (cap, depth, inheritedRoute) => {
    if (depth > maxDepth || visited.has(cap.capsule_id)) return null;
    visited.add(cap.capsule_id);
    const effectiveRoute = cap.model_route_ref ?? inheritedRoute ?? null;
    const rawChildren = sortCaps(childrenOf.get(cap.capsule_id) || []);
    let archivedChildrenCount = 0;
    const children = [];
    for (const child of rawChildren) {
      const archived = isArchivedCapsule(child);
      if (archived) archivedChildrenCount += 1;
      if (archived && !includeArchived) continue;
      const built = buildNode(child, depth + 1, effectiveRoute);
      if (built) children.push(built);
    }
    return {
      capsule: cap,
      capsule_id: cap.capsule_id,
      depth,
      indentPx: depth * INDENT_PX_PER_LEVEL,
      canCreateSubAgent: canNodeCreateSubAgent(cap),
      constraints: childCreationConstraints(cap, inheritedRoute),
      inheritedModelRouteRef: effectiveRoute,
      archivedChildrenCount,
      children
    };
  };

  const tree = [];
  for (const root of sortCaps(roots)) {
    if (isArchivedCapsule(root) && !includeArchived) continue;
    const node = buildNode(root, 0, null);
    if (node) tree.push(node);
  }
  // Surface any disconnected cycle members safely as top-level orphans without looping
  for (const cap of sortCaps(list)) {
    if (visited.has(cap.capsule_id)) continue;
    if (isArchivedCapsule(cap) && !includeArchived) continue;
    const node = buildNode(cap, 0, null);
    if (node) tree.push(node);
  }
  return tree;
}
