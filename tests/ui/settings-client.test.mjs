import assert from "node:assert/strict";
import test from "node:test";

import {
  preferencesFromSettingsSnapshot,
  SettingsClient,
  SettingsClientError
} from "../../src/agent_rocko/ui/settings-client.js";

const APP_SCOPE = "app:agent-rocko";
const USER_SCOPE = "user:user";

function settingsSnapshot(revision = 0, values = {}) {
  const selected = {
    "general.show_welcome": true,
    "appearance.theme": "midnight",
    "appearance.density": "comfortable",
    "appearance.motion": "full",
    ...values
  };
  return {
    schema_version: 1,
    catalog_sha256: "a".repeat(64),
    scopes: [
      { kind: "app", scope_id: "agent-rocko" },
      { kind: "user", scope_id: "user" }
    ],
    scope_revisions: { [APP_SCOPE]: 0, [USER_SCOPE]: revision },
    items: Object.entries(selected).map(([key, effectiveValue]) => ({
      definition: { key },
      effective_value: effectiveValue
    })),
    after_key: null,
    next_after_key: null,
    has_more: false
  };
}

function mutationResult(revision = 1) {
  return {
    schema_version: 1,
    current_revision: revision,
    changed_keys: [],
    deleted_keys: []
  };
}

function storage(values, { failRemoval = false } = {}) {
  const data = new Map(Object.entries(values));
  const removed = [];
  return {
    data,
    removed,
    getItem(key) { return data.has(key) ? data.get(key) : null; },
    removeItem(key) {
      removed.push(key);
      if (failRemoval) throw new Error("storage removal failed");
      data.delete(key);
    }
  };
}

const LEGACY = {
  "agent-rocko.show-welcome": "hidden",
  "agent-rocko.theme": "contrast",
  "agent-rocko.density": "compact",
  "agent-rocko.motion": "reduced"
};

test("the exported preference helper maps the four durable definitions", () => {
  assert.deepEqual(
    preferencesFromSettingsSnapshot(settingsSnapshot(3, {
      "general.show_welcome": false,
      "appearance.theme": "daylight",
      "appearance.density": "compact",
      "appearance.motion": "reduced"
    })),
    {
      showWelcome: false,
      theme: "daylight",
      density: "compact",
      motion: "reduced"
    }
  );
});

test("every mounted appearance theme survives the durable settings projection", () => {
  for (const theme of ["midnight", "mono", "daylight", "contrast", "aurora", "ocean", "plum", "ember", "sand"]) {
    assert.equal(
      preferencesFromSettingsSnapshot(settingsSnapshot(3, { "appearance.theme": theme })).theme,
      theme
    );
  }
});

test("legacy preferences migrate only at revision zero with no marker", async () => {
  const calls = [];
  let committed = false;
  const applicationClient = {
    async invoke(path, options = {}) {
      calls.push({ path, options });
      if (path.startsWith("/settings?")) {
        return committed
          ? settingsSnapshot(1, {
            "general.show_welcome": false,
            "appearance.theme": "contrast",
            "appearance.density": "compact",
            "appearance.motion": "reduced"
          })
          : settingsSnapshot(0);
      }
      committed = true;
      return mutationResult(1);
    }
  };
  const legacyStorage = storage(LEGACY);
  const client = new SettingsClient(applicationClient, {
    idempotencyKeyFactory: () => "settings-migration-test"
  });
  const result = await client.migrateLegacyPreferences({ storage: legacyStorage });
  assert.equal(result.migrated, true);
  assert.equal(result.cleanupComplete, true);
  const mutation = calls.find((call) => call.path === "/settings/actions");
  assert.equal(mutation.options.body.expected_revision, 0);
  assert.deepEqual(mutation.options.body.local_preferences, LEGACY);
  assert.deepEqual(legacyStorage.removed.slice().sort(), Object.keys(LEGACY).sort());
  assert.equal(legacyStorage.data.size, 0);
  assert.equal(calls.length, 3);
});

test("uncertain legacy migration reuses one identity after a revision-zero reread", async () => {
  const mutationIds = [];
  let attempts = 0;
  let committed = false;
  const applicationClient = {
    async invoke(path, options = {}) {
      if (path.startsWith("/settings?")) {
        return committed
          ? settingsSnapshot(1, {
            "general.show_welcome": false,
            "appearance.theme": "contrast",
            "appearance.density": "compact",
            "appearance.motion": "reduced"
          })
          : settingsSnapshot(0);
      }
      attempts += 1;
      mutationIds.push(options.body.idempotency_key);
      if (attempts === 1) throw new TypeError("connection ended before response");
      committed = true;
      return mutationResult(1);
    }
  };
  let generatedIds = 0;
  const legacyStorage = storage(LEGACY);
  const client = new SettingsClient(applicationClient, {
    idempotencyKeyFactory: () => `settings-migration-replay-${++generatedIds}`
  });

  await assert.rejects(
    client.migrateLegacyPreferences({ storage: legacyStorage }),
    /connection ended before response/
  );
  assert.equal(legacyStorage.data.size, 4);
  const result = await client.migrateLegacyPreferences({ storage: legacyStorage });

  assert.equal(result.migrated, true);
  assert.deepEqual(mutationIds, [
    "settings-migration-replay-1",
    "settings-migration-replay-1"
  ]);
  assert.equal(generatedIds, 1);
  assert.equal(legacyStorage.data.size, 0);
});

test("pending legacy migration rejects changed local input without a new command", async () => {
  let mutationCount = 0;
  const applicationClient = {
    async invoke(path) {
      if (path.startsWith("/settings?")) return settingsSnapshot(0);
      mutationCount += 1;
      throw new TypeError("connection ended before response");
    }
  };
  const legacyStorage = storage(LEGACY);
  const client = new SettingsClient(applicationClient, {
    idempotencyKeyFactory: () => "settings-migration-pending"
  });

  await assert.rejects(
    client.migrateLegacyPreferences({ storage: legacyStorage }),
    /connection ended before response/
  );
  legacyStorage.data.set("agent-rocko.theme", "mono");
  await assert.rejects(
    client.migrateLegacyPreferences({ storage: legacyStorage }),
    (error) => error instanceof SettingsClientError &&
      error.code === "settings.client_migration_pending_input_changed"
  );
  assert.equal(mutationCount, 1);
  assert.equal(legacyStorage.data.size, 4);
});

test("existing durable user state wins and legacy keys are only cleaned", async () => {
  let mutations = 0;
  const applicationClient = {
    async invoke(path) {
      if (path === "/settings/actions") mutations += 1;
      return settingsSnapshot(4, { "appearance.theme": "mono" });
    }
  };
  const legacyStorage = storage({
    ...LEGACY,
    "agent-rocko.theme": "not-a-valid-legacy-theme"
  });
  const client = new SettingsClient(applicationClient);
  const result = await client.migrateLegacyPreferences({ storage: legacyStorage });
  assert.equal(result.migrated, false);
  assert.equal(result.snapshot.scope_revisions[USER_SCOPE], 4);
  assert.equal(mutations, 0);
  assert.equal(legacyStorage.data.size, 0);
});

test("invalid local values at revision zero fail without deleting recovery data", async () => {
  const legacyStorage = storage({ ...LEGACY, "agent-rocko.motion": "instant" });
  const client = new SettingsClient({ invoke: async () => settingsSnapshot(0) });
  await assert.rejects(
    client.migrateLegacyPreferences({ storage: legacyStorage }),
    (error) => error instanceof SettingsClientError &&
      error.code === "settings.client_legacy_value_invalid"
  );
  assert.equal(legacyStorage.removed.length, 0);
  assert.equal(legacyStorage.data.size, 4);
});

test("direct migration commands reject every nonzero expected revision", () => {
  const client = new SettingsClient({ invoke: async () => mutationResult() });
  assert.throws(
    () => client.migrateLocalPreferences({
      scope: USER_SCOPE,
      expectedRevision: 1,
      idempotencyKey: "migration-command",
      localPreferences: LEGACY
    }),
    (error) => error instanceof SettingsClientError &&
      error.code === "settings.client_migration_revision"
  );
});

test("bounded mutations execute serially and preserve call order", async () => {
  let releaseFirst;
  let active = 0;
  let maximumActive = 0;
  const observed = [];
  const firstGate = new Promise((resolve) => { releaseFirst = resolve; });
  const applicationClient = {
    async invoke(_path, options) {
      active += 1;
      maximumActive = Math.max(maximumActive, active);
      observed.push(options.body.idempotency_key);
      if (observed.length === 1) await firstGate;
      active -= 1;
      return mutationResult(observed.length);
    }
  };
  const client = new SettingsClient(applicationClient);
  const first = client.apply({
    scope: USER_SCOPE,
    expectedRevision: 0,
    idempotencyKey: "setting-first",
    changes: [{ operation: "set", key: "appearance.theme", value: "mono" }]
  });
  const second = client.apply({
    scope: USER_SCOPE,
    expectedRevision: 1,
    idempotencyKey: "setting-second",
    changes: [{ operation: "set", key: "appearance.theme", value: "contrast" }]
  });
  await new Promise((resolve) => setImmediate(resolve));
  assert.deepEqual(observed, ["setting-first"]);
  releaseFirst();
  await Promise.all([first, second]);
  assert.deepEqual(observed, ["setting-first", "setting-second"]);
  assert.equal(maximumActive, 1);
});

test("the Settings mutation queue fails closed at its configured bound", async () => {
  let release;
  const gate = new Promise((resolve) => { release = resolve; });
  const client = new SettingsClient(
    { invoke: async () => { await gate; return mutationResult(); } },
    { maxMutationQueue: 1 }
  );
  const first = client.apply({
    scope: USER_SCOPE,
    expectedRevision: 0,
    idempotencyKey: "setting-held",
    changes: [{ operation: "set", key: "appearance.theme", value: "mono" }]
  });
  assert.throws(
    () => client.apply({
      scope: USER_SCOPE,
      expectedRevision: 1,
      idempotencyKey: "setting-overflow",
      changes: [{ operation: "set", key: "appearance.theme", value: "contrast" }]
    }),
    (error) => error instanceof SettingsClientError &&
      error.code === "settings.client_mutation_queue_full"
  );
  release();
  await first;
});

test("migration reports incomplete cleanup without hiding a committed setting", async () => {
  let revision = 0;
  const applicationClient = {
    async invoke(path) {
      if (path === "/settings/actions") {
        revision = 1;
        return mutationResult(1);
      }
      return settingsSnapshot(revision, revision ? {
        "general.show_welcome": false,
        "appearance.theme": "contrast",
        "appearance.density": "compact",
        "appearance.motion": "reduced"
      } : {});
    }
  };
  const client = new SettingsClient(applicationClient, {
    idempotencyKeyFactory: () => "settings-migration-cleanup-test"
  });
  const result = await client.migrateLegacyPreferences({
    storage: storage(LEGACY, { failRemoval: true })
  });
  assert.equal(result.migrated, true);
  assert.equal(result.cleanupComplete, false);
  assert.equal(result.snapshot.scope_revisions[USER_SCOPE], 1);
});
