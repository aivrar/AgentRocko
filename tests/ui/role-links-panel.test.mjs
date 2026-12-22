import test from "node:test";
import assert from "node:assert/strict";

import {
  ROLE_LINK_PRESET_OPTIONS,
  ROLE_LINK_COPY,
  eligibleLinkCapsules,
  buildConnectRolesPayload,
  buildDisconnectRolesPayload,
  formatRoleLinksRows
} from "../../src/agent_rocko/ui/role-links-panel.js";

test("role-links-panel builds exact connect_roles and disconnect_roles payloads", () => {
  assert.equal(ROLE_LINK_PRESET_OPTIONS[0].value, "message");
  assert.match(ROLE_LINK_COPY.summary, /Neither gains control/);

  const caps = eligibleLinkCapsules([
    { capsule_id: "role-a", name: "Role A", status: "active", capsule_kind: "worker" },
    { capsule_id: "role-b", name: "Role B", status: "idle", capsule_kind: "worker" },
    { capsule_id: "old-c", name: "Old", status: "archived", capsule_kind: "worker" }
  ]);
  assert.deepEqual(caps.map((c) => c.capsule_id), ["role-a", "role-b"]);

  const conn = buildConnectRolesPayload("role-a", "role-b", "message", "cmd-1");
  assert.deepEqual(conn, {
    action: "connect_roles",
    capsule_a: "role-a",
    capsule_b: "role-b",
    preset: "message",
    command_id: "cmd-1"
  });

  const disc = buildDisconnectRolesPayload("role-a", "role-b", "cmd-2");
  assert.deepEqual(disc, {
    action: "disconnect_roles",
    capsule_a: "role-a",
    capsule_b: "role-b",
    command_id: "cmd-2"
  });

  assert.throws(() => buildConnectRolesPayload("role-a", "role-a", "message"), /different roles/);
  assert.throws(() => buildConnectRolesPayload("role-a", "role-b", "bad_preset"), /Unsupported/);

  const rows = formatRoleLinksRows([
    { pair: ["role-a", "role-b"], preset: "message_read", direction: "two_way", managed_by_connect: true, grant_ids: ["connect-1", "connect-2"] },
    { pair: ["rocko", "role-a"], preset: "message", direction: "two_way", managed_by_connect: false, grant_ids: [] }
  ]);
  assert.equal(rows.length, 1);
  assert.equal(rows[0].label, "role-a \u2194 role-b");
  assert.equal(rows[0].preset, "message_read");
});
