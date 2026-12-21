"use strict";

const SETTINGS_PATH = "/settings";
const SETTINGS_ACTIONS_PATH = "/settings/actions";
const MAX_SCOPES = 6;
const MAX_PAGE_SIZE = 100;
const MAX_CHANGES = 128;
const MAX_ACTIVE_REQUESTS = 4;
const MAX_MUTATION_QUEUE = 16;
const MAX_SEARCH_LENGTH = 128;
const MAX_EVENT_SEQUENCE = Number.MAX_SAFE_INTEGER;
const SETTING_KEY = /^[a-z][a-z0-9_-]*(?:\.[a-z][a-z0-9_-]*)+$/;
const IDENTIFIER = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$/;
const SCOPE_KINDS = Object.freeze([
  "app",
  "user",
  "project",
  "capsule",
  "engine_profile",
  "session"
]);
const SCOPE_ORDER = new Map(SCOPE_KINDS.map((kind, index) => [kind, index]));
const LEGACY_PREFERENCES = Object.freeze({
  "agent-rocko.show-welcome": Object.freeze(["shown", "hidden"]),
  "agent-rocko.theme": Object.freeze([
    "midnight", "mono", "daylight", "contrast", "aurora", "ocean", "plum", "ember", "sand"
  ]),
  "agent-rocko.density": Object.freeze(["comfortable", "compact"]),
  "agent-rocko.motion": Object.freeze(["full", "reduced"])
});
const LEGACY_KEYS = Object.freeze(Object.keys(LEGACY_PREFERENCES));

function boundedInteger(value, name, minimum, maximum) {
  if (!Number.isSafeInteger(value) || value < minimum || value > maximum) {
    throw new RangeError(`${name} must be within [${minimum}, ${maximum}]`);
  }
  return value;
}

function normalizeScope(scope) {
  if (typeof scope === "string") {
    const separator = scope.indexOf(":");
    if (separator < 1) throw new TypeError("scope is invalid");
    scope = { kind: scope.slice(0, separator), scope_id: scope.slice(separator + 1) };
  }
  if (
    !scope ||
    typeof scope !== "object" ||
    !SCOPE_ORDER.has(scope.kind) ||
    typeof scope.scope_id !== "string" ||
    !IDENTIFIER.test(scope.scope_id)
  ) {
    throw new TypeError("scope is invalid");
  }
  return Object.freeze({ kind: scope.kind, scope_id: scope.scope_id });
}

function scopeText(scope) {
  const normalized = normalizeScope(scope);
  return `${normalized.kind}:${normalized.scope_id}`;
}

function normalizeScopes(scopes) {
  if (!Array.isArray(scopes) || scopes.length < 1 || scopes.length > MAX_SCOPES) {
    throw new RangeError(`scopes must contain within [1, ${MAX_SCOPES}] entries`);
  }
  const normalized = scopes.map(normalizeScope);
  const identities = normalized.map(scopeText);
  if (new Set(identities).size !== identities.length) {
    throw new SettingsClientError("Scopes must be unique", {
      code: "settings.client_scope_duplicate"
    });
  }
  for (let index = 1; index < normalized.length; index += 1) {
    if (SCOPE_ORDER.get(normalized[index - 1].kind) >= SCOPE_ORDER.get(normalized[index].kind)) {
      throw new SettingsClientError("Scopes must be ordered from broadest to narrowest", {
        code: "settings.client_scope_order"
      });
    }
  }
  return normalized;
}

function optionalText(value, name, maximum = 512) {
  if (value === null || value === undefined) return null;
  if (typeof value !== "string" || value.length > maximum || /[\u0000\r\n]/.test(value)) {
    throw new TypeError(`${name} is invalid`);
  }
  return value;
}

function validateId(value, name) {
  if (typeof value !== "string" || !IDENTIFIER.test(value)) {
    throw new TypeError(`${name} is invalid`);
  }
  return value;
}

function validateSettingValue(value, name) {
  if (Array.isArray(value) && value.every(item => typeof item === "string")) return value.slice();
  if (!["boolean", "string", "number"].includes(typeof value) ||
      (typeof value === "number" && !Number.isFinite(value))) {
    throw new TypeError(`${name} must be a finite JSON scalar or a list of strings`);
  }
  return value;
}

function normalizeChanges(changes) {
  if (!Array.isArray(changes) || changes.length < 1 || changes.length > MAX_CHANGES) {
    throw new RangeError(`changes must contain within [1, ${MAX_CHANGES}] entries`);
  }
  const seen = new Set();
  return changes.map((change) => {
    if (
      !change ||
      typeof change !== "object" ||
      typeof change.key !== "string" ||
      change.key.length > 128 ||
      !SETTING_KEY.test(change.key)
    ) {
      throw new TypeError("Settings change is invalid");
    }
    if (seen.has(change.key)) throw new TypeError("Settings change keys must be unique");
    seen.add(change.key);
    if (change.operation === "delete" && Object.keys(change).length === 2) {
      return { operation: "delete", key: change.key };
    }
    if (change.operation === "set" && Object.keys(change).length === 3) {
      return {
        operation: "set",
        key: change.key,
        value: validateSettingValue(change.value, "change value")
      };
    }
    throw new TypeError("Settings change is invalid");
  });
}

function normalizeLegacyPreferences(preferences) {
  if (!preferences || typeof preferences !== "object" ||
      Object.keys(preferences).length !== LEGACY_KEYS.length ||
      !LEGACY_KEYS.every((key) => Object.hasOwn(preferences, key))) {
    throw new TypeError("localPreferences must contain exactly four legacy keys");
  }
  const normalized = {};
  for (const key of LEGACY_KEYS) {
    const value = preferences[key];
    if (!LEGACY_PREFERENCES[key].includes(value)) {
      throw new TypeError(`${key} is invalid`);
    }
    normalized[key] = value;
  }
  return normalized;
}

function validateSettingsSnapshot(snapshot) {
  if (
    !snapshot ||
    typeof snapshot !== "object" ||
    snapshot.schema_version !== 1 ||
    !Array.isArray(snapshot.scopes) ||
    snapshot.scopes.length < 1 ||
    snapshot.scopes.length > MAX_SCOPES ||
    !snapshot.scope_revisions ||
    typeof snapshot.scope_revisions !== "object" ||
    !Array.isArray(snapshot.items) ||
    snapshot.items.length > MAX_PAGE_SIZE ||
    typeof snapshot.has_more !== "boolean"
  ) {
    throw new SettingsClientError("Settings snapshot is invalid", {
      code: "settings.client_invalid_snapshot"
    });
  }
  return snapshot;
}

function validateSettingsEventPage(page) {
  if (
    !page ||
    typeof page !== "object" ||
    page.schema_version !== 1 ||
    !Array.isArray(page.events) ||
    page.events.length > MAX_PAGE_SIZE ||
    !Number.isSafeInteger(page.next_after_sequence) ||
    typeof page.has_more !== "boolean" ||
    typeof page.resync_required !== "boolean"
  ) {
    throw new SettingsClientError("Settings event page is invalid", {
      code: "settings.client_invalid_events"
    });
  }
  return page;
}

function validateMutationResult(result) {
  if (
    !result ||
    typeof result !== "object" ||
    result.schema_version !== 1 ||
    !Number.isSafeInteger(result.current_revision) ||
    !Array.isArray(result.changed_keys) ||
    !Array.isArray(result.deleted_keys)
  ) {
    throw new SettingsClientError("Settings mutation result is invalid", {
      code: "settings.client_invalid_mutation"
    });
  }
  return result;
}

function validateStorage(storage) {
  if (
    !storage ||
    typeof storage.getItem !== "function" ||
    typeof storage.removeItem !== "function"
  ) {
    throw new TypeError("storage must implement getItem/removeItem");
  }
  return storage;
}

function effectivePreferenceValues(snapshot) {
  const byKey = new Map();
  for (const item of snapshot.items) {
    const key = item?.definition?.key;
    if (typeof key === "string") byKey.set(key, item.effective_value);
  }
  const showWelcome = byKey.get("general.show_welcome");
  const theme = byKey.get("appearance.theme");
  const density = byKey.get("appearance.density");
  const motion = byKey.get("appearance.motion");
  if (
    typeof showWelcome !== "boolean" ||
    !LEGACY_PREFERENCES["agent-rocko.theme"].includes(theme) ||
    !LEGACY_PREFERENCES["agent-rocko.density"].includes(density) ||
    !LEGACY_PREFERENCES["agent-rocko.motion"].includes(motion)
  ) {
    throw new SettingsClientError("Durable preference snapshot is incomplete", {
      code: "settings.client_preference_snapshot_incomplete"
    });
  }
  return {
    "agent-rocko.show-welcome": showWelcome ? "shown" : "hidden",
    "agent-rocko.theme": theme,
    "agent-rocko.density": density,
    "agent-rocko.motion": motion
  };
}

export function preferencesFromSettingsSnapshot(snapshot) {
  const legacy = effectivePreferenceValues(validateSettingsSnapshot(snapshot));
  return Object.freeze({
    showWelcome: legacy["agent-rocko.show-welcome"] === "shown",
    theme: legacy["agent-rocko.theme"],
    density: legacy["agent-rocko.density"],
    motion: legacy["agent-rocko.motion"]
  });
}

function sameLegacyPreferences(snapshot, preferences) {
  const effective = effectivePreferenceValues(snapshot);
  return LEGACY_KEYS.every((key) => effective[key] === preferences[key]);
}

function sameLegacyStorageValues(left, right) {
  return LEGACY_KEYS.every((key) => left[key] === right[key]);
}

function defaultIdempotencyKey() {
  if (typeof globalThis.crypto?.randomUUID !== "function") {
    throw new SettingsClientError("Secure idempotency identity is unavailable", {
      code: "settings.client_identity_unavailable"
    });
  }
  return `settings-migration-${globalThis.crypto.randomUUID()}`;
}

function isConflict(error) {
  if ([
    "settings.revision_conflict",
    "settings.idempotency_conflict"
  ].includes(error?.code)) return true;
  return error?.status === 409 && !error?.code;
}

export class SettingsClientError extends Error {
  constructor(message, { code = "settings.client_error", cause = null } = {}) {
    super(message, cause === null ? undefined : { cause });
    this.name = "SettingsClientError";
    this.code = code;
  }
}

export class SettingsMigrationConflictError extends SettingsClientError {
  constructor(message, { cause = null } = {}) {
    super(message, { code: "settings.client_migration_conflict", cause });
    this.name = "SettingsMigrationConflictError";
  }
}

export class SettingsClient {
  constructor(
    applicationClient,
    {
      requestTimeoutMs = 5000,
      maxActiveRequests = MAX_ACTIVE_REQUESTS,
      maxMutationQueue = MAX_MUTATION_QUEUE,
      idempotencyKeyFactory = defaultIdempotencyKey
    } = {}
  ) {
    if (!applicationClient || typeof applicationClient.invoke !== "function") {
      throw new TypeError("applicationClient must provide invoke()");
    }
    if (typeof idempotencyKeyFactory !== "function") {
      throw new TypeError("idempotencyKeyFactory must be a function");
    }
    this._applicationClient = applicationClient;
    this._requestTimeoutMs = boundedInteger(
      requestTimeoutMs,
      "requestTimeoutMs",
      1,
      15 * 60 * 1000
    );
    this._maxActiveRequests = boundedInteger(
      maxActiveRequests,
      "maxActiveRequests",
      1,
      MAX_ACTIVE_REQUESTS
    );
    this._idempotencyKeyFactory = idempotencyKeyFactory;
    this._maxMutationQueue = boundedInteger(
      maxMutationQueue,
      "maxMutationQueue",
      1,
      MAX_MUTATION_QUEUE
    );
    this._activeControllers = new Set();
    this._mutationTail = Promise.resolve();
    this._queuedMutations = 0;
    this._pendingLegacyMigration = null;
    this._disposed = false;
  }

  get disposed() {
    return this._disposed;
  }

  readEffective(
    {
      scopes,
      area = null,
      search = null,
      afterKey = null,
      limit = 50,
      signal = null
    } = {}
  ) {
    const normalizedScopes = normalizeScopes(scopes);
    const selectedLimit = boundedInteger(limit, "limit", 1, MAX_PAGE_SIZE);
    const query = new URLSearchParams();
    query.set("view", "effective");
    for (const scope of normalizedScopes) query.append("scopes", scopeText(scope));
    const selectedArea = optionalText(area, "area", 64);
    const rawSearch = optionalText(search, "search", MAX_SEARCH_LENGTH);
    const selectedSearch = rawSearch === null ? null : rawSearch.trim();
    if (selectedSearch !== null && (!selectedSearch || selectedSearch.length > MAX_SEARCH_LENGTH)) {
      throw new TypeError("search is invalid");
    }
    const selectedAfterKey = optionalText(afterKey, "afterKey", 128);
    if (selectedArea !== null) query.set("area", selectedArea);
    if (selectedSearch !== null) query.set("search", selectedSearch);
    if (selectedAfterKey !== null) query.set("after_key", selectedAfterKey);
    query.set("limit", String(selectedLimit));
    return this._invoke(`${SETTINGS_PATH}?${query.toString()}`, { signal })
      .then(validateSettingsSnapshot);
  }

  readEvents(
    { scopes, afterSequence = 0, limit = MAX_PAGE_SIZE, signal = null } = {}
  ) {
    const normalizedScopes = normalizeScopes(scopes);
    const selectedSequence = boundedInteger(
      afterSequence,
      "afterSequence",
      0,
      MAX_EVENT_SEQUENCE
    );
    const selectedLimit = boundedInteger(limit, "limit", 1, MAX_PAGE_SIZE);
    const query = new URLSearchParams();
    query.set("view", "events");
    for (const scope of normalizedScopes) query.append("scopes", scopeText(scope));
    query.set("after_sequence", String(selectedSequence));
    query.set("limit", String(selectedLimit));
    return this._invoke(`${SETTINGS_PATH}?${query.toString()}`, { signal })
      .then(validateSettingsEventPage);
  }

  apply(
    {
      scope,
      expectedRevision,
      idempotencyKey,
      dryRun = false,
      changes,
      signal = null
    } = {}
  ) {
    if (typeof dryRun !== "boolean") throw new TypeError("dryRun must be boolean");
    const payload = {
      action: "apply",
      scope: normalizeScope(scope),
      expected_revision: boundedInteger(
        expectedRevision,
        "expectedRevision",
        0,
        MAX_EVENT_SEQUENCE
      ),
      idempotency_key: validateId(idempotencyKey, "idempotencyKey"),
      dry_run: dryRun,
      changes: normalizeChanges(changes)
    };
    return this._enqueueMutation(() => this._invoke(SETTINGS_ACTIONS_PATH, {
      method: "POST",
      body: payload,
      signal
    }).then(validateMutationResult));
  }

  migrateLocalPreferences(
    {
      scope,
      expectedRevision,
      idempotencyKey,
      dryRun = false,
      localPreferences,
      signal = null
    } = {}
  ) {
    if (typeof dryRun !== "boolean") throw new TypeError("dryRun must be boolean");
    const normalizedScope = normalizeScope(scope);
    if (normalizedScope.kind !== "user") throw new TypeError("Migration scope must be user");
    if (expectedRevision !== 0) {
      throw new SettingsClientError("Legacy preference migration requires revision zero", {
        code: "settings.client_migration_revision"
      });
    }
    const payload = {
      action: "migrate_local_preferences",
      scope: normalizedScope,
      expected_revision: boundedInteger(
        expectedRevision,
        "expectedRevision",
        0,
        MAX_EVENT_SEQUENCE
      ),
      idempotency_key: validateId(idempotencyKey, "idempotencyKey"),
      dry_run: dryRun,
      local_preferences: normalizeLegacyPreferences(localPreferences)
    };
    return this._enqueueMutation(() => this._invoke(SETTINGS_ACTIONS_PATH, {
      method: "POST",
      body: payload,
      signal
    }).then(validateMutationResult));
  }

  migrateLegacyPreferences(options = {}) {
    return this._enqueueMutation(() => this._migrateLegacyPreferences(options));
  }

  async _migrateLegacyPreferences(
    {
      storage = globalThis.localStorage,
      appScope = "app:agent-rocko",
      userScope = "user:user",
      signal = null
    } = {}
  ) {
    this._assertUsable();
    const selectedStorage = validateStorage(storage);
    const normalizedAppScope = normalizeScope(appScope);
    const normalizedUserScope = normalizeScope(userScope);
    if (normalizedAppScope.kind !== "app" || normalizedUserScope.kind !== "user") {
      throw new TypeError("Legacy migration requires app and user scopes");
    }
    const appScopeText = scopeText(normalizedAppScope);
    const userScopeText = scopeText(normalizedUserScope);
    const pendingMigration = this._pendingLegacyMigration;
    if (
      pendingMigration !== null &&
      (pendingMigration.appScope !== appScopeText ||
        pendingMigration.userScope !== userScopeText)
    ) {
      throw new SettingsClientError("Pending legacy migration input changed", {
        code: "settings.client_migration_pending_input_changed"
      });
    }
    let snapshot = await this.readEffective({
      scopes: [normalizedAppScope, normalizedUserScope],
      limit: MAX_PAGE_SIZE,
      signal
    });
    const revisionKey = userScopeText;
    const currentRevision = snapshot.scope_revisions[revisionKey];
    if (!Number.isSafeInteger(currentRevision) || currentRevision < 0) {
      throw new SettingsClientError("User Settings revision is unavailable", {
        code: "settings.client_revision_unavailable"
      });
    }
    if (currentRevision > 0) {
      const migrated = pendingMigration !== null &&
        sameLegacyPreferences(snapshot, pendingMigration.preferences);
      this._pendingLegacyMigration = null;
      const cleanupComplete = this._removeLegacyStorage(selectedStorage);
      return Object.freeze({ migrated, cleanupComplete, snapshot });
    }

    const stored = Object.fromEntries(
      LEGACY_KEYS.map((key) => [key, selectedStorage.getItem(key)])
    );
    if (
      pendingMigration !== null &&
      !sameLegacyStorageValues(stored, pendingMigration.storageValues)
    ) {
      throw new SettingsClientError("Pending legacy migration input changed", {
        code: "settings.client_migration_pending_input_changed"
      });
    }
    const presentKeys = LEGACY_KEYS.filter((key) => stored[key] !== null);
    if (presentKeys.length === 0) {
      return Object.freeze({ migrated: false, cleanupComplete: true, snapshot });
    }
    for (const key of presentKeys) {
      if (!LEGACY_PREFERENCES[key].includes(stored[key])) {
        throw new SettingsClientError(`Legacy preference ${key} is invalid`, {
          code: "settings.client_legacy_value_invalid"
        });
      }
    }
    const effective = effectivePreferenceValues(snapshot);
    const preferences = Object.fromEntries(
      LEGACY_KEYS.map((key) => [key, stored[key] ?? effective[key]])
    );
    if (
      pendingMigration !== null &&
      !sameLegacyStorageValues(preferences, pendingMigration.preferences)
    ) {
      throw new SettingsClientError("Pending legacy migration input changed", {
        code: "settings.client_migration_pending_input_changed"
      });
    }
    const idempotencyKey = pendingMigration === null
      ? validateId(this._idempotencyKeyFactory(), "generated idempotency key")
      : pendingMigration.idempotencyKey;
    const command = {
      action: "migrate_local_preferences",
      scope: normalizedUserScope,
      expected_revision: 0,
      idempotency_key: idempotencyKey,
      dry_run: false,
      local_preferences: normalizeLegacyPreferences(preferences)
    };
    if (pendingMigration === null) {
      this._pendingLegacyMigration = Object.freeze({
        appScope: appScopeText,
        userScope: userScopeText,
        storageValues: Object.freeze({ ...stored }),
        preferences: Object.freeze({ ...command.local_preferences }),
        idempotencyKey
      });
    }

    try {
      await this._invoke(SETTINGS_ACTIONS_PATH, {
        method: "POST",
        body: command,
        signal
      }).then(validateMutationResult);
    } catch (error) {
      if (!isConflict(error)) throw error;
      snapshot = await this.readEffective({
        scopes: [normalizedAppScope, normalizedUserScope],
        limit: MAX_PAGE_SIZE,
        signal
      });
      const reconciledRevision = snapshot.scope_revisions[revisionKey];
      if (Number.isSafeInteger(reconciledRevision) && reconciledRevision > 0) {
        const migrated = sameLegacyPreferences(snapshot, command.local_preferences);
        this._pendingLegacyMigration = null;
        const cleanupComplete = this._removeLegacyStorage(selectedStorage);
        return Object.freeze({ migrated, cleanupComplete, snapshot });
      }
      throw new SettingsMigrationConflictError(
        "Legacy Settings migration could not be reconciled",
        { cause: error }
      );
    }

    snapshot = await this.readEffective({
      scopes: [normalizedAppScope, normalizedUserScope],
      limit: MAX_PAGE_SIZE,
      signal
    });
    const committedRevision = snapshot.scope_revisions[revisionKey];
    if (!Number.isSafeInteger(committedRevision) || committedRevision < 1) {
      throw new SettingsClientError("Legacy Settings migration could not be verified", {
        code: "settings.client_migration_verification_failed"
      });
    }
    const migrated = sameLegacyPreferences(snapshot, command.local_preferences);
    this._pendingLegacyMigration = null;
    const cleanupComplete = this._removeLegacyStorage(selectedStorage);
    return Object.freeze({ migrated, cleanupComplete, snapshot });
  }

  dispose() {
    if (this._disposed) return false;
    this._disposed = true;
    for (const controller of this._activeControllers) controller.abort();
    return true;
  }

  _removeLegacyStorage(storage) {
    let complete = true;
    for (const key of LEGACY_KEYS) {
      try {
        storage.removeItem(key);
      } catch (_error) {
        complete = false;
      }
    }
    return complete;
  }

  _invoke(path, { method = "GET", body = undefined, signal = null } = {}) {
    this._assertUsable();
    if (this._activeControllers.size >= this._maxActiveRequests) {
      throw new SettingsClientError("Settings client concurrency limit reached", {
        code: "settings.client_concurrency_limit"
      });
    }
    const controller = new AbortController();
    const relay = () => controller.abort();
    if (signal?.aborted) controller.abort();
    else signal?.addEventListener("abort", relay, { once: true });
    this._activeControllers.add(controller);
    return Promise.resolve().then(() => this._applicationClient.invoke(path, {
      method,
      body,
      timeoutMs: this._requestTimeoutMs,
      signal: controller.signal
    })).finally(() => {
      signal?.removeEventListener("abort", relay);
      this._activeControllers.delete(controller);
    });
  }

  _enqueueMutation(task) {
    this._assertUsable();
    if (this._queuedMutations >= this._maxMutationQueue) {
      throw new SettingsClientError("Settings mutation queue is full", {
        code: "settings.client_mutation_queue_full"
      });
    }
    this._queuedMutations += 1;
    const run = this._mutationTail.then(() => {
      this._assertUsable();
      return task();
    });
    this._mutationTail = run.catch(() => {}).finally(() => {
      this._queuedMutations -= 1;
    });
    return run;
  }

  _assertUsable() {
    if (this._disposed) {
      throw new SettingsClientError("Settings client is disposed", {
        code: "settings.client_disposed"
      });
    }
  }
}

export const SETTINGS_CLIENT_LIMITS = Object.freeze({
  maximumScopes: MAX_SCOPES,
  maximumPageSize: MAX_PAGE_SIZE,
  maximumChanges: MAX_CHANGES,
  maximumActiveRequests: MAX_ACTIVE_REQUESTS,
  maximumMutationQueue: MAX_MUTATION_QUEUE
});

export const SETTINGS_LEGACY_MIGRATION_KEYS = Object.freeze({
  preferences: LEGACY_KEYS
});
