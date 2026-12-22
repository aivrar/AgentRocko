// Simple two-way inter-role communication ("Role links") UI helpers & panel builder.
// Uses exact connect_roles / disconnect_roles actions; never sends raw grant pairs.

export const ROLE_LINK_PRESET_OPTIONS = Object.freeze([
  Object.freeze({ value: "message", label: "Message only", readWarning: false }),
  Object.freeze({ value: "message_read", label: "Message and read", readWarning: true }),
  Object.freeze({ value: "message_read_archive", label: "Message, read and archive", readWarning: true })
]);

export const ROLE_LINK_COPY = Object.freeze({
  summary: "Both roles can message each other. Neither gains control, budget, or authority.",
  readWarning: "Read lets the other role see this role's content."
});

export function eligibleLinkCapsules(capsules) {
  return (Array.isArray(capsules) ? capsules : [])
    .filter((cap) => cap && cap.capsule_id && !["archived", "terminated", "failed", "completed"].includes(cap.status))
    .map((cap) => ({ capsule_id: cap.capsule_id, name: cap.name || cap.display_name || cap.capsule_id, capsule_kind: cap.capsule_kind }));
}

export function buildConnectRolesPayload(capsuleA, capsuleB, preset = "message", commandId = "") {
  if (!capsuleA || !capsuleB) throw new TypeError("Select two roles to connect");
  if (capsuleA === capsuleB) throw new TypeError("Select two different roles");
  if (!ROLE_LINK_PRESET_OPTIONS.some((opt) => opt.value === preset)) {
    throw new TypeError("Unsupported role link preset");
  }
  const cmd = commandId || `connect-${capsuleA}-${capsuleB}-${preset}-${Date.now()}`.replace(/[^A-Za-z0-9._:/-]/g, "-").slice(0, 120);
  return { action: "connect_roles", capsule_a: capsuleA, capsule_b: capsuleB, preset, command_id: cmd };
}

export function buildDisconnectRolesPayload(capsuleA, capsuleB, commandId = "") {
  if (!capsuleA || !capsuleB) throw new TypeError("Select two roles to disconnect");
  if (capsuleA === capsuleB) throw new TypeError("Select two different roles");
  const cmd = commandId || `disconnect-${capsuleA}-${capsuleB}-${Date.now()}`.replace(/[^A-Za-z0-9._:/-]/g, "-").slice(0, 120);
  return { action: "disconnect_roles", capsule_a: capsuleA, capsule_b: capsuleB, command_id: cmd };
}

export function formatRoleLinksRows(links) {
  return (Array.isArray(links) ? links : [])
    .filter((row) => row && row.managed_by_connect === true && Array.isArray(row.pair) && row.pair.length === 2)
    .map((row) => ({
      pair: [row.pair[0], row.pair[1]],
      label: `${row.pair[0]} \u2194 ${row.pair[1]}`,
      preset: row.preset || "custom",
      direction: row.direction || "two_way",
      grantIds: Array.isArray(row.grant_ids) ? [...row.grant_ids] : []
    }));
}
