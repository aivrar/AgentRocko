"use strict";

import { curationCasefold, stripCurationWhitespace } from "./curation-unicode.js";

const ARTIFACT_ID = /^sha256:[0-9a-f]{64}$/;
const SHA256 = /^[0-9a-f]{64}$/;
const OPAQUE_ID = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$/;
const DEFAULT_TIMEOUT_MS = 5000;
const MAX_TIMEOUT_MS = 15 * 60 * 1000;
const MAX_PAGE_ITEMS = 99;
const MAX_PARENTS = 256;
const MAX_TEXT_PREVIEW_BYTES = 64 * 1024;
const MAX_NATIVE_PREVIEW_BYTES = 64 * 1024 * 1024;
const MAX_CURATION_BATCH = 64;
const MAX_CURATION_TAGS = 64;
const MAX_CURATION_COLLECTIONS = 32;
const MAX_CURATION_LABEL_CHARACTERS = 128;
const MAX_CURATION_LABEL_BYTES = 256;
const MAX_CURATION_NOTES_CHARACTERS = 4096;
const MAX_CURATION_NOTES_BYTES = 4096;
const MAX_CURATION_COMMAND_BYTES = 1024 * 1024;
const MAX_EXPORT_MEMBERS = 1000;
const MAX_EXPORT_BYTES = 10 * 1024 ** 3;
const MAX_RETENTION_ITEMS = 1000;
const ARCHIVE_TIMEOUT_MS = 10 * 60 * 1000;
const RETENTION_REASONS = ["deleted", "missing", "not_library_media", "retained"];
const TEXT_ENCODER = new TextEncoder();

export const ARTIFACT_CLIENT_LIMITS = Object.freeze({
  maximumPageItems: MAX_PAGE_ITEMS,
  maximumParents: MAX_PARENTS,
  maximumTextPreviewBytes: MAX_TEXT_PREVIEW_BYTES,
  maximumNativePreviewBytes: MAX_NATIVE_PREVIEW_BYTES,
  maximumCurationBatch: MAX_CURATION_BATCH,
  maximumCurationTags: MAX_CURATION_TAGS,
  maximumCurationCollections: MAX_CURATION_COLLECTIONS,
  maximumCurationLabelCharacters: MAX_CURATION_LABEL_CHARACTERS,
  maximumCurationLabelBytes: MAX_CURATION_LABEL_BYTES,
  maximumCurationNotesCharacters: MAX_CURATION_NOTES_CHARACTERS,
  maximumCurationNotesBytes: MAX_CURATION_NOTES_BYTES,
  maximumCurationCommandBytes: MAX_CURATION_COMMAND_BYTES,
  maximumExportMembers: MAX_EXPORT_MEMBERS,
  maximumRetentionItems: MAX_RETENTION_ITEMS
});

function artifactList(values, name, maximum) {
  if (!Array.isArray(values) || values.length < 1 || values.length > maximum) {
    throw new TypeError(`${name} must list 1 to ${maximum} artifacts`);
  }
  const selected = values.map((value) => artifactId(value, name));
  if (new Set(selected).size !== selected.length) throw new TypeError(`${name} must be distinct`);
  return selected;
}

export class ArtifactClientError extends Error {
  constructor(message, { code = "artifacts.client_invalid_response", cause = null } = {}) {
    super(message, cause === null ? undefined : { cause });
    this.name = "ArtifactClientError";
    this.code = code;
  }
}

function fail(message, code) {
  throw new ArtifactClientError(message, { code });
}

function object(value, name) {
  if (!value || typeof value !== "object" || Array.isArray(value)) fail(`${name} is invalid`);
  return value;
}

function exactFields(value, expected, name) {
  object(value, name);
  const actual = Object.keys(value).sort();
  const fields = [...expected].sort();
  if (actual.length !== fields.length || actual.some((field, index) => field !== fields[index])) {
    fail(`${name} fields differ from the contract`);
  }
  return value;
}

function inputExactFields(value, expected, name) {
  if (!value || typeof value !== "object" || Array.isArray(value)) throw new TypeError(`${name} must be an object`);
  const actual = Object.keys(value).sort();
  const fields = [...expected].sort();
  if (actual.length !== fields.length || actual.some((field, index) => field !== fields[index])) {
    throw new TypeError(`${name} fields differ from the contract`);
  }
  return value;
}

function artifactId(value, name = "artifact_id") {
  if (typeof value !== "string" || !ARTIFACT_ID.test(value)) fail(`${name} is invalid`);
  return value;
}

function safeInteger(value, name, minimum = 0, maximum = Number.MAX_SAFE_INTEGER) {
  if (!Number.isSafeInteger(value) || value < minimum || value > maximum) fail(`${name} is invalid`);
  return value;
}

function positiveJsonInteger(value, name) {
  if (!Number.isFinite(value) || !Number.isInteger(value) || value < 1) fail(`${name} is invalid`);
  return value;
}

function optionalOpaque(value, name) {
  if (value !== null && (typeof value !== "string" || !OPAQUE_ID.test(value))) fail(`${name} is invalid`);
}

function changeToken(value, name) {
  if (typeof value !== "string" || !SHA256.test(value)) fail(`${name} is invalid`);
  return value;
}

function responseBoolean(value, name) {
  if (typeof value !== "boolean") fail(`${name} is invalid`);
  return value;
}

function codePointLength(value) {
  return Array.from(value).length;
}

function compareUtf8(left, right) {
  const a = TEXT_ENCODER.encode(left);
  const b = TEXT_ENCODER.encode(right);
  const length = Math.min(a.byteLength, b.byteLength);
  for (let index = 0; index < length; index += 1) {
    if (a[index] !== b[index]) return a[index] - b[index];
  }
  return a.byteLength - b.byteLength;
}

function normalizeCurationLabel(value, name) {
  if (typeof value !== "string") throw new TypeError(`${name} must be text`);
  const normalized = stripCurationWhitespace(value).normalize("NFC");
  if (
    !normalized || codePointLength(normalized) > MAX_CURATION_LABEL_CHARACTERS ||
    TEXT_ENCODER.encode(normalized).byteLength > MAX_CURATION_LABEL_BYTES || /\p{C}/u.test(normalized)
  ) throw new RangeError(`${name} is not a bounded curation label`);
  return normalized;
}

function normalizeCurationLabels(value, name, maximum) {
  if (!Array.isArray(value)) throw new TypeError(`${name} must be an array`);
  if (value.length > maximum) throw new RangeError(`${name} exceeds its item bound`);
  const byKey = new Map();
  value.forEach((item, index) => {
    const display = normalizeCurationLabel(item, `${name}[${index}]`);
    const key = curationCasefold(display);
    const previous = byKey.get(key);
    if (previous === undefined || compareUtf8(display, previous) < 0) byKey.set(key, display);
  });
  return [...byKey.entries()]
    .sort(([left], [right]) => compareUtf8(left, right))
    .map(([, display]) => display);
}

function normalizeCurationNotes(value, name = "notes") {
  if (typeof value !== "string") throw new TypeError(`${name} must be text`);
  const normalized = value.normalize("NFC").replace(/\r\n?/g, "\n");
  if (
    codePointLength(normalized) > MAX_CURATION_NOTES_CHARACTERS ||
    TEXT_ENCODER.encode(normalized).byteLength > MAX_CURATION_NOTES_BYTES ||
    /[\0\x01-\x08\x0B\x0C\x0E-\x1F\x7F-\x9F]/u.test(normalized)
  ) throw new RangeError(`${name} exceeds its bound or contains unsafe control text`);
  return normalized;
}

function normalizeCurationDesired(value, name = "desired") {
  inputExactFields(value, ["tags", "collections", "notes", "pinned"], name);
  if (typeof value.pinned !== "boolean") throw new TypeError(`${name}.pinned must be boolean`);
  return {
    tags: normalizeCurationLabels(value.tags, `${name}.tags`, MAX_CURATION_TAGS),
    collections: normalizeCurationLabels(
      value.collections,
      `${name}.collections`,
      MAX_CURATION_COLLECTIONS
    ),
    notes: normalizeCurationNotes(value.notes, `${name}.notes`),
    pinned: value.pinned
  };
}

function desiredStateIsPresent(value) {
  return value.pinned || value.notes.length > 0 || value.tags.length > 0 || value.collections.length > 0;
}

function sameTextSet(left, right) {
  if (left.length !== right.length) return false;
  const values = new Set(left);
  return right.every((item) => values.has(item));
}

function sameDesired(left, right) {
  return (
    left.pinned === right.pinned && left.notes === right.notes &&
    sameTextSet(left.tags, right.tags) && sameTextSet(left.collections, right.collections)
  );
}

function validateCurationDesired(value, name = "desired") {
  let desired;
  try {
    desired = normalizeCurationDesired(value, name);
  } catch (cause) {
    throw new ArtifactClientError(`${name} is invalid`, { cause });
  }
  if (!sameDesired(desired, value)) fail(`${name} is not canonical`);
  return desired;
}

function validateCurationState(value, expectedArtifactId, name = "curation state") {
  const state = exactFields(value, [
    "schema_version", "artifact_id", "revision", "change_token", "present", "tags",
    "collections", "notes", "pinned", "updated_at_ns"
  ], name);
  if (state.schema_version !== 1 || state.artifact_id !== expectedArtifactId) fail(`${name} identity is invalid`);
  safeInteger(state.revision, `${name}.revision`, 0);
  changeToken(state.change_token, `${name}.change_token`);
  responseBoolean(state.present, `${name}.present`);
  const desired = validateCurationDesired({
    tags: state.tags,
    collections: state.collections,
    notes: state.notes,
    pinned: state.pinned
  }, `${name}.desired`);
  if (state.present !== desiredStateIsPresent(desired)) fail(`${name}.present disagrees with its desired state`);
  if (state.revision === 0) {
    if (state.present || state.updated_at_ns !== null) fail(`${name} absent state is inconsistent`);
  } else {
    positiveJsonInteger(state.updated_at_ns, `${name}.updated_at_ns`);
  }
  return state;
}

function normalizeCurationItems(value) {
  if (!Array.isArray(value)) throw new TypeError("items must be an array");
  if (value.length < 1 || value.length > MAX_CURATION_BATCH) {
    throw new RangeError(`items must contain between 1 and ${MAX_CURATION_BATCH} entries`);
  }
  const items = value.map((raw, index) => {
    inputExactFields(raw, ["artifactId", "expectedRevision", "expectedChangeToken", "desired"], `items[${index}]`);
    if (typeof raw.artifactId !== "string" || !ARTIFACT_ID.test(raw.artifactId)) {
      throw new TypeError(`items[${index}].artifactId is invalid`);
    }
    if (typeof raw.expectedChangeToken !== "string" || !SHA256.test(raw.expectedChangeToken)) {
      throw new TypeError(`items[${index}].expectedChangeToken is invalid`);
    }
    return {
      artifact_id: raw.artifactId,
      expected_revision: boundedInteger(
        raw.expectedRevision,
        `items[${index}].expectedRevision`,
        0,
        Number.MAX_SAFE_INTEGER
      ),
      expected_change_token: raw.expectedChangeToken,
      desired: normalizeCurationDesired(raw.desired, `items[${index}].desired`)
    };
  }).sort((left, right) => left.artifact_id.localeCompare(right.artifact_id));
  if (items.some((item, index) => index > 0 && item.artifact_id === items[index - 1].artifact_id)) {
    throw new TypeError("items contains duplicate artifact identities");
  }
  return items;
}

function requestWithinCurationBound(value) {
  let encoded;
  try {
    encoded = JSON.stringify(value);
  } catch (cause) {
    throw new TypeError("curation request must be finite JSON", { cause });
  }
  if (encoded === undefined || TEXT_ENCODER.encode(encoded).byteLength > MAX_CURATION_COMMAND_BYTES) {
    throw new RangeError("curation request exceeds its byte bound");
  }
  return value;
}

function validateCurationEffects(value, expected, name) {
  const effects = exactFields(value, [
    "curation_mutated", "curation_rows_changed", "retention_references_created",
    "retention_references_removed", "immutable_manifest_mutated", "artifact_inventory_mutated",
    "artifact_bytes_written", "process_started", "network_used"
  ], name);
  Object.entries(expected).forEach(([field, expectedValue]) => {
    if (effects[field] !== expectedValue) fail(`${name}.${field} disagrees with the result`);
  });
  return effects;
}

function responseDesiredForRequest(value, request, name) {
  const desired = validateCurationDesired(value, name);
  if (!sameDesired(desired, request.desired)) fail(`${name} differs from the request`);
  return desired;
}

function validateCurationPreview(value, requestItems = null) {
  const preview = exactFields(value, [
    "schema_version", "action", "applied", "replayed", "artifact_inventory_revision",
    "curation_revision", "items", "effects"
  ], "artifact curation preview");
  if (
    preview.schema_version !== 1 || preview.action !== "curation_preview" ||
    preview.applied !== false || preview.replayed !== false
  ) fail("artifact curation preview identity is invalid");
  safeInteger(preview.artifact_inventory_revision, "artifact curation preview artifact_inventory_revision", 1);
  safeInteger(preview.curation_revision, "artifact curation preview curation_revision", 0);
  if (
    !Array.isArray(preview.items) || preview.items.length < 1 ||
    preview.items.length > MAX_CURATION_BATCH ||
    (requestItems !== null && preview.items.length !== requestItems.length)
  ) fail("artifact curation preview item count is invalid");

  let changedCount = 0;
  const seen = new Set();
  preview.items.forEach((raw, index) => {
    const item = exactFields(raw, [
      "artifact_id", "current", "desired", "would_change", "next_revision", "next_change_token"
    ], `artifact curation preview item ${index}`);
    const expected = requestItems === null ? null : requestItems[index];
    artifactId(item.artifact_id, `artifact curation preview item ${index}.artifact_id`);
    if (
      seen.has(item.artifact_id) ||
      (index > 0 && preview.items[index - 1].artifact_id >= item.artifact_id) ||
      (expected !== null && item.artifact_id !== expected.artifact_id)
    ) {
      fail("artifact curation preview item identity differs");
    }
    seen.add(item.artifact_id);
    const current = validateCurationState(item.current, item.artifact_id, `artifact curation preview item ${index}.current`);
    const desired = expected === null
      ? validateCurationDesired(item.desired, `artifact curation preview item ${index}.desired`)
      : responseDesiredForRequest(item.desired, expected, `artifact curation preview item ${index}.desired`);
    if (
      expected !== null &&
      (current.revision !== expected.expected_revision || current.change_token !== expected.expected_change_token)
    ) fail("artifact curation preview concurrency identity differs");
    responseBoolean(item.would_change, `artifact curation preview item ${index}.would_change`);
    const expectedChange = !sameDesired(current, desired);
    if (item.would_change !== expectedChange) fail("artifact curation preview change truth is invalid");
    const expectedRevision = current.revision + Number(item.would_change);
    if (item.next_revision !== expectedRevision) fail("artifact curation preview next revision is invalid");
    changeToken(item.next_change_token, `artifact curation preview item ${index}.next_change_token`);
    if (!item.would_change && item.next_change_token !== current.change_token) {
      fail("artifact curation no-op change token differs");
    }
    changedCount += Number(item.would_change);
  });
  validateCurationEffects(preview.effects, {
    curation_mutated: false,
    curation_rows_changed: 0,
    retention_references_created: 0,
    retention_references_removed: 0,
    immutable_manifest_mutated: false,
    artifact_inventory_mutated: false,
    artifact_bytes_written: false,
    process_started: false,
    network_used: false
  }, "artifact curation preview effects");
  if (changedCount > MAX_CURATION_BATCH) fail("artifact curation preview change count is invalid");
  return preview;
}

function applyItemsFromPreview(value) {
  const preview = validateCurationPreview(value);
  return {
    preview,
    requestItems: preview.items.map((item) => ({
      artifact_id: item.artifact_id,
      expected_revision: item.current.revision,
      expected_change_token: item.current.change_token,
      desired: {
        tags: [...item.desired.tags],
        collections: [...item.desired.collections],
        notes: item.desired.notes,
        pinned: item.desired.pinned
      }
    }))
  };
}

function validateCurationApply(value, preview, idempotencyKey) {
  const receipt = exactFields(value, [
    "schema_version", "action", "applied", "idempotency_key", "replayed",
    "artifact_inventory_revision", "curation_revision", "items", "effects"
  ], "artifact curation receipt");
  if (
    receipt.schema_version !== 1 || receipt.action !== "curation_apply" || receipt.applied !== true ||
    receipt.idempotency_key !== idempotencyKey || typeof receipt.replayed !== "boolean"
  ) fail("artifact curation receipt identity is invalid");
  safeInteger(receipt.artifact_inventory_revision, "artifact curation receipt artifact_inventory_revision", 1);
  safeInteger(receipt.curation_revision, "artifact curation receipt curation_revision", 0);
  if (!Array.isArray(receipt.items) || receipt.items.length !== preview.items.length) {
    fail("artifact curation receipt item count is invalid");
  }
  let changedCount = 0;
  let createdCount = 0;
  let removedCount = 0;
  receipt.items.forEach((raw, index) => {
    const item = exactFields(raw, [
      "artifact_id", "prior_revision", "state", "changed", "pin_reference_created",
      "pin_reference_removed"
    ], `artifact curation receipt item ${index}`);
    const proof = preview.items[index];
    if (item.artifact_id !== proof.artifact_id || item.prior_revision !== proof.current.revision) {
      fail("artifact curation receipt item identity differs");
    }
    const state = validateCurationState(item.state, item.artifact_id, `artifact curation receipt item ${index}.state`);
    if (
      state.revision !== proof.next_revision || state.change_token !== proof.next_change_token ||
      !sameDesired(state, proof.desired) || item.changed !== proof.would_change
    ) fail("artifact curation receipt transition differs from its preview");
    responseBoolean(item.changed, `artifact curation receipt item ${index}.changed`);
    responseBoolean(item.pin_reference_created, `artifact curation receipt item ${index}.pin_reference_created`);
    responseBoolean(item.pin_reference_removed, `artifact curation receipt item ${index}.pin_reference_removed`);
    const expectedCreated = item.changed && !proof.current.pinned && proof.desired.pinned;
    const expectedRemoved = item.changed && proof.current.pinned && !proof.desired.pinned;
    if (item.pin_reference_created !== expectedCreated || item.pin_reference_removed !== expectedRemoved) {
      fail("artifact curation receipt pin transition differs");
    }
    changedCount += Number(item.changed);
    createdCount += Number(item.pin_reference_created);
    removedCount += Number(item.pin_reference_removed);
  });
  validateCurationEffects(receipt.effects, {
    curation_mutated: changedCount > 0,
    curation_rows_changed: changedCount,
    retention_references_created: createdCount,
    retention_references_removed: removedCount,
    immutable_manifest_mutated: false,
    artifact_inventory_mutated: false,
    artifact_bytes_written: false,
    process_started: false,
    network_used: false
  }, "artifact curation receipt effects");
  return receipt;
}

function curationIdempotencyKey(value) {
  if (typeof value !== "string" || !OPAQUE_ID.test(value)) throw new TypeError("idempotencyKey is invalid");
  return value;
}

function boundedInteger(value, name, minimum, maximum) {
  if (!Number.isSafeInteger(value) || value < minimum || value > maximum) {
    throw new RangeError(`${name} must be within [${minimum}, ${maximum}]`);
  }
  return value;
}

function optionalSignal(value) {
  if (value === null) return null;
  if (
    !value || typeof value !== "object" || typeof value.aborted !== "boolean" ||
    typeof value.addEventListener !== "function" || typeof value.removeEventListener !== "function"
  ) throw new TypeError("signal must be an AbortSignal or null");
  return value;
}

function assertApplicationClient(client) {
  if (!client || typeof client.invoke !== "function") throw new TypeError("applicationClient must provide invoke()");
}

// The bare lower-case type/subtype of a media type that already passed artifactMediaFamily:
// "Text/Plain; charset=utf-8" gives "text/plain". Use it for lookups by type.
export function artifactBareMediaType(value) {
  return typeof value === "string" ? value.split(";", 1)[0].replace(/ +$/u, "").toLowerCase() : "";
}

// The bare lower-case type for a valid media type, otherwise null. A media type is type/subtype
// and then optional "; name=value" parameters, for example "text/plain; charset=utf-8". Only the
// part before the first ";" is the type, so parameters may hold spaces. The server stores
// printable ASCII only (product_artifacts._media_type), so anything else, control characters
// included, is refused.
export function validArtifactMediaType(value) {
  if (typeof value !== "string" || value.length > 255 || /[^\x20-\x7e]/u.test(value)) return null;
  const type = artifactBareMediaType(value);
  return type.includes("/") && !/\s/u.test(type) ? type : null;
}

function validatedMediaType(value) {
  const type = validArtifactMediaType(value);
  if (type === null) fail("media_type is invalid");
  return type;
}

// The server's own family rule, used by its Library filter: the part before "/", with
// application/* as "data". Every other type is "other".
function serverMediaFamily(type) {
  const family = type.split("/", 1)[0];
  if (["image", "audio", "video", "text"].includes(family)) return family;
  return family === "application" ? "data" : "other";
}

export function artifactMediaFamily(value) {
  const type = validatedMediaType(value);
  // Captions are data to the server's filter but text to a reader, so the type mark and the
  // preview treat them as text; the Library filter check below follows the server instead.
  return type === "application/x-subrip" ? "text" : serverMediaFamily(type);
}

export function validateArtifactSummary(value, name = "artifact") {
  const artifact = exactFields(value, [
    "schema_version", "artifact_id", "sha256", "size_bytes", "media_type",
    "created_at_ns", "producer", "operation_id", "job_id", "parent_artifact_ids"
  ], name);
  const identity = artifactId(artifact.artifact_id, `${name}.artifact_id`);
  if (
    artifact.schema_version !== 1 || typeof artifact.sha256 !== "string" ||
    !SHA256.test(artifact.sha256) || identity !== `sha256:${artifact.sha256}`
  ) fail(`${name} identity is invalid`);
  safeInteger(artifact.size_bytes, `${name}.size_bytes`, 1);
  artifactMediaFamily(artifact.media_type);
  positiveJsonInteger(artifact.created_at_ns, `${name}.created_at_ns`);
  if (typeof artifact.producer !== "string" || !OPAQUE_ID.test(artifact.producer)) fail(`${name}.producer is invalid`);
  optionalOpaque(artifact.operation_id, `${name}.operation_id`);
  optionalOpaque(artifact.job_id, `${name}.job_id`);
  if (!Array.isArray(artifact.parent_artifact_ids) || artifact.parent_artifact_ids.length > MAX_PARENTS) {
    fail(`${name}.parent_artifact_ids exceeds its bound`);
  }
  const parents = new Set();
  for (const parent of artifact.parent_artifact_ids) {
    artifactId(parent, `${name}.parent_artifact_id`);
    if (parent === identity || parents.has(parent)) fail(`${name}.parent_artifact_ids is invalid`);
    parents.add(parent);
  }
  return artifact;
}

function validateArtifactWatermark(value, section) {
  const watermark = exactFields(value, [
    "provider_id", "page", "generation", "revision", "sequence", "change_token", "items"
  ], "artifact watermark");
  const page = exactFields(watermark.page, ["after", "next", "has_more"], "artifact watermark page");
  if (
    watermark.provider_id !== section.provider_id || page.after !== section.page.after_artifact_id ||
    page.next !== section.page.next_artifact_id || page.has_more !== section.page.has_more ||
    watermark.generation !== null || watermark.sequence !== null || watermark.change_token !== null
  ) fail("artifact watermark disagrees with its page");
  safeInteger(watermark.revision, "artifact watermark revision", 1);
  if (!Array.isArray(watermark.items) || watermark.items.length !== section.artifacts.length) {
    fail("artifact item watermark count is invalid");
  }
  watermark.items.forEach((item, index) => {
    exactFields(item, ["item_id", "generation", "revision", "sequence", "change_token"], `artifact watermark item ${index}`);
    const artifact = section.artifacts[index];
    if (
      item.item_id !== artifact.artifact_id || item.change_token !== artifact.sha256 ||
      item.generation !== null || item.revision !== null || item.sequence !== null
    ) fail("artifact item watermark is invalid");
  });
  return watermark;
}

export function validateArtifactPage(value, { afterArtifactId, limit, expectedRevision = null }) {
  const section = exactFields(value, ["provider_id", "page", "artifacts", "health", "watermark"], "artifact section");
  const page = exactFields(section.page, ["after_artifact_id", "next_artifact_id", "has_more", "requested_limit"], "artifact page");
  if (
    section.provider_id !== "product-artifact-store" || page.after_artifact_id !== afterArtifactId ||
    page.requested_limit !== limit || typeof page.has_more !== "boolean" ||
    !Array.isArray(section.artifacts) || section.artifacts.length > limit
  ) fail("artifact page contract is invalid");
  section.artifacts.forEach((item, index) => validateArtifactSummary(item, `artifact[${index}]`));
  const identities = section.artifacts.map((item) => item.artifact_id);
  if (identities.some((identity, index) => index > 0 && identities[index - 1] >= identity)) {
    fail("artifact page is not unique and sorted");
  }
  const expectedNext = identities.length ? identities[identities.length - 1] : afterArtifactId;
  if (page.next_artifact_id !== expectedNext) fail("artifact page cursor is invalid");
  const health = object(section.health, "artifact health");
  if (health.provider_id !== section.provider_id) fail("artifact health belongs to another provider");
  const watermark = validateArtifactWatermark(section.watermark, section);
  if (expectedRevision !== null && watermark.revision !== expectedRevision) {
    fail("The Media Library changed; refresh from the first page", "artifacts.client_inventory_changed");
  }
  return section;
}

export function validateArtifactDetail(value, expectedArtifactId) {
  artifactId(expectedArtifactId, "expectedArtifactId");
  const detail = exactFields(value, ["manifest", "curation", "transfer"], "artifact detail");
  const manifest = validateArtifactManifest(detail.manifest, expectedArtifactId);
  validateCurationState(detail.curation, expectedArtifactId, "curation");

  const transfer = object(detail.transfer, "transfer");
  const canonical = `/api/v1/artifacts/${encodeURIComponent(expectedArtifactId)}/content`;
  if (
    transfer.remote_content_path !== canonical || transfer.size_bytes !== manifest.size_bytes ||
    transfer.remote_binary_available !== true || transfer.remote_ranges_available !== true
  ) fail("artifact transfer descriptor is invalid");
  return detail;
}

function validateArtifactManifest(value, expectedArtifactId) {
  const manifest = object(value, "manifest");
  validateArtifactSummary({
    schema_version: manifest.schema_version,
    artifact_id: manifest.artifact_id,
    sha256: manifest.sha256,
    size_bytes: manifest.size_bytes,
    media_type: manifest.media_type,
    created_at_ns: manifest.created_at_ns,
    producer: manifest.producer,
    operation_id: manifest.operation_id,
    job_id: manifest.job_id,
    parent_artifact_ids: manifest.parent_artifact_ids
  }, "manifest");
  if (manifest.artifact_id !== expectedArtifactId) fail("artifact detail returned another identity");
  object(manifest.provenance, "manifest.provenance");
  object(manifest.metadata, "manifest.metadata");
  return manifest;
}

function validateMediaPage(value, request) {
  const page = exactFields(value, [
    "schema_version", "artifact_inventory_revision", "curation_revision",
    "artifacts", "next_after_artifact_id", "has_more", ...(Object.hasOwn(value ?? {}, "names") ? ["names"] : [])
  ], "media page");
  if (page.schema_version !== 1 || !Array.isArray(page.artifacts) || page.artifacts.length > request.limit) {
    fail("media page exceeds its contract");
  }
  safeInteger(page.artifact_inventory_revision, "media page.artifact_inventory_revision", 1);
  safeInteger(page.curation_revision, "media page.curation_revision", 0);
  if (request.expectedArtifactInventoryRevision !== null &&
      page.artifact_inventory_revision !== request.expectedArtifactInventoryRevision) {
    fail("The Media Library changed; refresh from the first page", "artifacts.client_inventory_changed");
  }
  if (request.expectedCurationRevision !== null && page.curation_revision !== request.expectedCurationRevision) {
    fail("Media organization changed; refresh from the first page", "artifacts.client_inventory_changed");
  }
  // One item that fails its own check is left out and reported, so it cannot hide the rest of the page.
  // Checks on the whole response (envelope, order, filters, cursor) still fail the page.
  const artifacts = [];
  const skipped = [];
  page.artifacts.forEach((item, index) => {
    try {
      artifacts.push(validateArtifactSummary(item, "item"));
    } catch (error) {
      if (!(error instanceof ArtifactClientError)) throw error;
      skipped.push(Object.freeze({ index, reason: error.message }));
    }
  });
  // Identity and names are checked over every item the server sent, shown or left out, using each
  // item's id when it is well formed. A left-out item cannot hide a repeat of another id (or of the
  // page's own cursor), so Next cannot loop on it, and the names must cover it as well.
  const sentIds = [];
  for (const item of page.artifacts) {
    const identity = item?.artifact_id;
    if (typeof identity === "string" && ARTIFACT_ID.test(identity)) sentIds.push(identity);
  }
  const seen = new Set(request.afterArtifactId === null ? [] : [request.afterArtifactId]);
  for (const identity of sentIds) {
    if (seen.has(identity)) fail("media page repeats an artifact identity");
    seen.add(identity);
  }
  const names = page.names === undefined ? {} : object(page.names, "media names");
  if (page.names !== undefined && (Object.keys(names).length !== page.artifacts.length ||
      sentIds.some(id => typeof names[id] !== "string" || names[id].length > 2048))) fail("media names do not match the page");
  let previous = null;
  for (const artifact of artifacts) {
    // JSON numbers cannot preserve nanosecond ties at current epoch values.
    // The server validates exact (created_at_ns, artifact_id) keyset order.
    if (previous !== null && (
      (request.sort === "newest" && artifact.created_at_ns > previous.created_at_ns) ||
      (request.sort === "oldest" && artifact.created_at_ns < previous.created_at_ns) ||
      (request.sort === "size" && artifact.size_bytes > previous.size_bytes) ||
      (request.sort === "name" && compareUtf8(names[artifact.artifact_id] || artifact.artifact_id, names[previous.artifact_id] || previous.artifact_id) < 0))) {
      fail("media page violates the requested sort");
    }
    previous = artifact;
    if (request.family !== "all" && serverMediaFamily(validatedMediaType(artifact.media_type)) !== request.family) {
      fail("media page violates its family filter");
    }
    if (request.query && ![
      artifact.artifact_id, names[artifact.artifact_id], artifact.media_type, artifact.producer, artifact.operation_id, artifact.job_id
    ].some((field) => String(field || "").toLowerCase().includes(request.query.toLowerCase()))) {
      fail("media page violates its search filter");
    }
  }
  // The server's cursor is the last item it sent, shown or not.
  if (typeof page.has_more !== "boolean" ||
      (page.has_more && page.artifacts.length !== request.limit) ||
      (page.has_more && (typeof page.next_after_artifact_id !== "string" || !ARTIFACT_ID.test(page.next_after_artifact_id))) ||
      page.next_after_artifact_id !== (page.has_more ? page.artifacts[page.artifacts.length - 1]?.artifact_id : null)) {
    fail("media page continuation is invalid");
  }
  const shownNames = {};
  for (const artifact of artifacts) {
    if (Object.hasOwn(names, artifact.artifact_id)) shownNames[artifact.artifact_id] = names[artifact.artifact_id];
  }
  return Object.freeze({
    artifactInventoryRevision: page.artifact_inventory_revision,
    curationRevision: page.curation_revision,
    artifacts: Object.freeze(artifacts),
    names: Object.freeze(shownNames),
    skipped: Object.freeze(skipped),
    nextAfterArtifactId: page.next_after_artifact_id,
    hasMore: page.has_more
  });
}

// Plain words for the items validateMediaPage left out; empty when none were.
export function describeSkippedMediaItems(skipped) {
  if (!Array.isArray(skipped) || skipped.length === 0) return "";
  const reasons = [...new Set(skipped.map((item) => item.reason))];
  const listed = reasons.slice(0, 3).join("; ") +
    (reasons.length > 3 ? `; and ${reasons.length - 3} more ${reasons.length - 3 === 1 ? "problem" : "problems"}` : "");
  return `${skipped.length} ${skipped.length === 1 ? "item" : "items"} could not be shown: ${listed}.`;
}

function validateCurationPage(value, request) {
  const page = exactFields(
    value,
    [
      "schema_version",
      "artifact_inventory_revision",
      "curation_revision",
      "entries",
      "next_after_artifact_id",
      "has_more"
    ],
    "artifact curation page"
  );
  if (page.schema_version !== 1 || !Array.isArray(page.entries) || page.entries.length > request.limit) {
    fail("artifact curation page exceeds its contract");
  }
  safeInteger(page.artifact_inventory_revision, "artifact curation page.artifact_inventory_revision", 1);
  safeInteger(page.curation_revision, "artifact curation page.curation_revision", 0);
  if (
    request.expectedArtifactInventoryRevision !== null &&
    page.artifact_inventory_revision !== request.expectedArtifactInventoryRevision
  ) fail("The Media Library changed; refresh from the first page", "artifacts.client_inventory_changed");
  if (
    request.expectedCurationRevision !== null &&
    page.curation_revision !== request.expectedCurationRevision
  ) fail("Media organization changed; refresh from the first page", "artifacts.client_inventory_changed");
  const entries = page.entries.map((value, index) => {
    const entry = exactFields(value, ["manifest", "curation"], `artifact curation entry ${index}`);
    const manifest = validateArtifactManifest(entry.manifest, entry.manifest?.artifact_id);
    const curation = validateCurationState(entry.curation, manifest.artifact_id, `artifact curation entry ${index}.curation`);
    if (!curation.present) fail("artifact curation page contains an absent record");
    const tag = request.tag === null ? null : curationCasefold(request.tag);
    const collection = request.collection === null ? null : curationCasefold(request.collection);
    if (tag !== null && !curation.tags.some((item) => curationCasefold(item) === tag)) {
      fail("artifact curation page violates its tag filter");
    }
    if (collection !== null && !curation.collections.some((item) => curationCasefold(item) === collection)) {
      fail("artifact curation page violates its collection filter");
    }
    if (request.pinned !== null && curation.pinned !== request.pinned) {
      fail("artifact curation page violates its pinned filter");
    }
    return Object.freeze({ manifest, curation });
  });
  const identities = entries.map((entry) => entry.manifest.artifact_id);
  if (identities.some((identity, index) => index > 0 && identities[index - 1] >= identity)) {
    fail("artifact curation page is not unique and sorted");
  }
  const expectedNext = page.has_more && identities.length ? identities.at(-1) : null;
  if (
    typeof page.has_more !== "boolean" ||
    page.next_after_artifact_id !== expectedNext ||
    (page.next_after_artifact_id !== null && !ARTIFACT_ID.test(page.next_after_artifact_id))
  ) fail("artifact curation continuation is invalid");
  return Object.freeze({
    artifactInventoryRevision: page.artifact_inventory_revision,
    curationRevision: page.curation_revision,
    entries: Object.freeze(entries),
    nextAfterArtifactId: page.next_after_artifact_id,
    hasMore: page.has_more
  });
}

function decodeBase64(value) {
  if (typeof value !== "string" || !/^(?:[A-Za-z0-9+/]{4})*(?:[A-Za-z0-9+/]{2}==|[A-Za-z0-9+/]{3}=)?$/.test(value)) {
    fail("artifact content encoding is invalid");
  }
  try {
    return Uint8Array.from(globalThis.atob(value), (character) => character.charCodeAt(0));
  } catch (cause) {
    throw new ArtifactClientError("artifact content encoding is invalid", { cause });
  }
}

export function nativeArtifactContentPath(value) {
  artifactId(value);
  return `/api/ui/v1/artifacts/${encodeURIComponent(value)}/content`;
}

// storage-keep: the keep settings may clean the media of finished work. Wherever such work is still listed, a picture,
// player or video whose file was cleaned shows this note instead of a broken element. The server says "cleaned"
// (artifacts.cleaned) only for an item it removed; any other load failure is left as it is.
export const MEDIA_CLEANED_WORDS = "Media cleaned: removed to free space. The work that made it is still listed.";
const NATIVE_CONTENT_PATH = /^\/api\/ui\/v1\/artifacts\/([^/?#]+)\/content$/;

export function nativeArtifactIdOf(source, base = "http://localhost/") {
  if (typeof source !== "string" || !source) return null;
  let path;
  try { path = new URL(source, base).pathname; } catch { return null; }
  const match = NATIVE_CONTENT_PATH.exec(path);
  if (!match) return null;
  let value;
  try { value = decodeURIComponent(match[1]); } catch { return null; }
  return ARTIFACT_ID.test(value) ? value : null;
}

export function watchCleanedMedia(client, documentRef = globalThis.document) {
  if (!client || typeof client.readDetail !== "function" || typeof documentRef?.addEventListener !== "function") return () => {};
  // Only "cleaned" is remembered (and a question still in flight): an item that is there now may be cleaned later.
  const answers = new Map();
  const cleaned = (identity) => {
    if (!answers.has(identity)) {
      if (answers.size >= 512) answers.clear();
      const asked = client.readDetail(identity).then(() => false, (error) => error?.code === "artifacts.cleaned");
      answers.set(identity, asked);
      asked.then((gone) => { if (!gone && answers.get(identity) === asked) answers.delete(identity); }, () => {});
    }
    return answers.get(identity);
  };
  const identityOf = (target) => nativeArtifactIdOf(target.currentSrc || target.getAttribute?.("src") || target.src || "", documentRef.baseURI);
  const onError = (event) => {
    const target = event?.target;
    const tag = typeof target?.tagName === "string" ? target.tagName.toUpperCase() : "";
    if (!["IMG", "AUDIO", "VIDEO", "SOURCE"].includes(tag)) return;
    const media = tag === "SOURCE" ? target.parentElement : target;
    const identity = identityOf(target);
    if (!identity || !media?.parentNode) return;
    cleaned(identity).then((gone) => {
      if (!gone || !media.parentNode) return;
      // The player may have moved on to another source while the server was asked: then it is not this note's.
      if ((tag === "SOURCE" && target.parentElement !== media) || identityOf(target) !== identity) return;
      const note = documentRef.createElement("span");
      note.className = "media-cleaned";
      note.dataset.mediaCleaned = "true";
      note.setAttribute("role", "note");
      note.textContent = MEDIA_CLEANED_WORDS;
      media.replaceWith(note);
    }, () => {});
  };
  documentRef.addEventListener("error", onError, true);
  return () => documentRef.removeEventListener("error", onError, true);
}

export class ArtifactClient {
  constructor(applicationClient, { requestTimeoutMs = DEFAULT_TIMEOUT_MS } = {}) {
    assertApplicationClient(applicationClient);
    this._applicationClient = applicationClient;
    this._requestTimeoutMs = boundedInteger(requestTimeoutMs, "requestTimeoutMs", 1, MAX_TIMEOUT_MS);
  }

  async readPage({ afterArtifactId = null, expectedRevision = null, limit = 24, signal = null } = {}) {
    if (afterArtifactId !== null && (typeof afterArtifactId !== "string" || !ARTIFACT_ID.test(afterArtifactId))) {
      throw new TypeError("afterArtifactId is invalid");
    }
    if (expectedRevision !== null) boundedInteger(expectedRevision, "expectedRevision", 1, Number.MAX_SAFE_INTEGER);
    const selectedLimit = boundedInteger(limit, "limit", 1, MAX_PAGE_ITEMS);
    const query = new URLSearchParams({
      operations_limit: "1",
      artifacts_limit: String(selectedLimit),
      supplemental_provider: "orchestrator-graph",
      supplemental_limit: "1"
    });
    if (afterArtifactId !== null) query.set("artifacts_after", afterArtifactId);
    const result = await this._applicationClient.invoke(`/product/state?${query}`, {
      timeoutMs: this._requestTimeoutMs,
      signal: optionalSignal(signal)
    });
    if (!result || result.schema_version !== 1) fail("product-state response is invalid");
    return validateArtifactPage(result.artifacts, { afterArtifactId, limit: selectedLimit, expectedRevision });
  }

  async readDetail(value, { signal = null } = {}) {
    if (typeof value !== "string" || !ARTIFACT_ID.test(value)) throw new TypeError("artifactId is invalid");
    const result = await this._applicationClient.invoke(`/artifacts/${encodeURIComponent(value)}`, {
      timeoutMs: this._requestTimeoutMs,
      signal: optionalSignal(signal)
    });
    return validateArtifactDetail(result, value);
  }

  async readMediaPage({
    query = "", family = "all", afterArtifactId = null,
    source = "", subdir = "", prefix = "", promptId = "", since = null, sort = "newest",
    expectedArtifactInventoryRevision = null, expectedCurationRevision = null,
    limit = 24, tag = null, collection = null, pinned = null, signal = null
  } = {}) {
    if (typeof query !== "string" || new TextEncoder().encode(query).length > 512 || /[\u0000-\u001f\u007f]/u.test(query)) {
      throw new TypeError("query must be control-free text within 512 UTF-8 bytes");
    }
    if (!["all", "image", "audio", "video", "text", "data", "other"].includes(family)) throw new TypeError("family is invalid");
    if (afterArtifactId !== null && (typeof afterArtifactId !== "string" || !ARTIFACT_ID.test(afterArtifactId))) {
      throw new TypeError("afterArtifactId is invalid");
    }
    if (expectedArtifactInventoryRevision !== null) {
      boundedInteger(expectedArtifactInventoryRevision, "expectedArtifactInventoryRevision", 1, Number.MAX_SAFE_INTEGER);
    }
    if (expectedCurationRevision !== null) {
      boundedInteger(expectedCurationRevision, "expectedCurationRevision", 0, Number.MAX_SAFE_INTEGER);
    }
    const selectedLimit = boundedInteger(limit, "limit", 1, MAX_PAGE_ITEMS);
    const selectedTag = tag === null ? null : normalizeCurationLabel(tag, "tag");
    const selectedCollection = collection === null ? null : normalizeCurationLabel(collection, "collection");
    if (pinned !== null && typeof pinned !== "boolean") throw new TypeError("pinned must be boolean or null");
    const parameters = new URLSearchParams({ action: "media_page", limit: String(selectedLimit), family });
    if (!["newest", "oldest", "name", "size"].includes(sort)) throw new TypeError("media sort is invalid");
    if (sort !== "newest") parameters.set("sort", sort);
    for (const [name, value] of Object.entries({source, subdir, prefix, prompt_id: promptId})) {
      if (typeof value !== "string" || new TextEncoder().encode(value).length > 512 || /[\u0000-\u001f\u007f]/u.test(value)) throw new TypeError(`${name} is invalid`);
      if (value) parameters.set(name, value);
    }
    if (since !== null) { boundedInteger(since, "since", 0, 9000000000); parameters.set("since", String(since)); }
    const selectedQuery = query.trim();
    if (selectedQuery) parameters.set("query", selectedQuery);
    if (afterArtifactId !== null) parameters.set("after_artifact_id", afterArtifactId);
    if (expectedArtifactInventoryRevision !== null) parameters.set("expected_artifact_inventory_revision", String(expectedArtifactInventoryRevision));
    if (expectedCurationRevision !== null) parameters.set("expected_curation_revision", String(expectedCurationRevision));
    if (selectedTag !== null) parameters.set("tag", selectedTag);
    if (selectedCollection !== null) parameters.set("collection", selectedCollection);
    if (pinned !== null) parameters.set("pinned", String(pinned));
    const result = await this._applicationClient.invoke(`/artifacts/curation?${parameters}`, {
      timeoutMs: this._requestTimeoutMs,
      signal: optionalSignal(signal)
    });
    return validateMediaPage(result, {
      afterArtifactId, limit: selectedLimit, family, query: selectedQuery, sort,
      expectedArtifactInventoryRevision, expectedCurationRevision
    });
  }

  async readCurationPage({
    afterArtifactId = null,
    expectedArtifactInventoryRevision = null,
    expectedCurationRevision = null,
    limit = 24,
    tag = null,
    collection = null,
    pinned = null,
    signal = null
  } = {}) {
    if (afterArtifactId !== null && (typeof afterArtifactId !== "string" || !ARTIFACT_ID.test(afterArtifactId))) {
      throw new TypeError("afterArtifactId is invalid");
    }
    if (expectedArtifactInventoryRevision !== null) {
      boundedInteger(expectedArtifactInventoryRevision, "expectedArtifactInventoryRevision", 1, Number.MAX_SAFE_INTEGER);
    }
    if (expectedCurationRevision !== null) {
      boundedInteger(expectedCurationRevision, "expectedCurationRevision", 0, Number.MAX_SAFE_INTEGER);
    }
    const selectedLimit = boundedInteger(limit, "limit", 1, MAX_PAGE_ITEMS);
    const selectedTag = tag === null ? null : normalizeCurationLabel(tag, "tag");
    const selectedCollection = collection === null ? null : normalizeCurationLabel(collection, "collection");
    if (pinned !== null && typeof pinned !== "boolean") throw new TypeError("pinned must be boolean or null");
    const query = new URLSearchParams({ action: "curation_page", limit: String(selectedLimit) });
    if (afterArtifactId !== null) query.set("after_artifact_id", afterArtifactId);
    if (expectedArtifactInventoryRevision !== null) query.set("expected_artifact_inventory_revision", String(expectedArtifactInventoryRevision));
    if (expectedCurationRevision !== null) query.set("expected_curation_revision", String(expectedCurationRevision));
    if (selectedTag !== null) query.set("tag", selectedTag);
    if (selectedCollection !== null) query.set("collection", selectedCollection);
    if (pinned !== null) query.set("pinned", String(pinned));
    const request = {
      limit: selectedLimit,
      tag: selectedTag,
      collection: selectedCollection,
      pinned,
      expectedArtifactInventoryRevision,
      expectedCurationRevision
    };
    const result = await this._applicationClient.invoke(`/artifacts/curation?${query}`, {
      timeoutMs: this._requestTimeoutMs,
      signal: optionalSignal(signal)
    });
    return validateCurationPage(result, request);
  }

  async readTextPreview(value, { sizeBytes, signal = null } = {}) {
    if (typeof value !== "string" || !ARTIFACT_ID.test(value)) throw new TypeError("artifactId is invalid");
    const selectedSize = boundedInteger(sizeBytes, "sizeBytes", 1, Number.MAX_SAFE_INTEGER);
    const endExclusive = Math.min(selectedSize, MAX_TEXT_PREVIEW_BYTES);
    const query = new URLSearchParams({ start: "0", end_exclusive: String(endExclusive) });
    const result = await this._applicationClient.invoke(`/artifacts/${encodeURIComponent(value)}/content?${query}`, {
      timeoutMs: this._requestTimeoutMs,
      signal: optionalSignal(signal)
    });
    const payload = object(result, "artifact content");
    if (
      payload.artifact_id !== value || payload.start !== 0 || payload.end_exclusive !== endExclusive ||
      payload.size_bytes !== selectedSize || payload.content_encoding !== "base64"
    ) fail("artifact content range is invalid");
    const bytes = decodeBase64(payload.content);
    if (bytes.byteLength !== endExclusive) fail("artifact content length is invalid");
    return Object.freeze({
      text: new TextDecoder("utf-8", { fatal: false }).decode(bytes),
      truncated: endExclusive < selectedSize
    });
  }

  async previewCuration({ items, signal = null } = {}) {
    const selectedItems = normalizeCurationItems(items);
    const body = requestWithinCurationBound({ action: "curation_preview", items: selectedItems });
    const result = await this._applicationClient.invoke("/artifacts/actions", {
      method: "POST",
      body,
      timeoutMs: this._requestTimeoutMs,
      signal: optionalSignal(signal)
    });
    return validateCurationPreview(result, selectedItems);
  }

  async applyCuration({ preview, idempotencyKey, signal = null } = {}) {
    const proof = applyItemsFromPreview(preview);
    const selectedKey = curationIdempotencyKey(idempotencyKey);
    const body = requestWithinCurationBound({
      action: "curation_apply",
      items: proof.requestItems,
      idempotency_key: selectedKey
    });
    const result = await this._applicationClient.invoke("/artifacts/actions", {
      method: "POST",
      body,
      timeoutMs: this._requestTimeoutMs,
      signal: optionalSignal(signal)
    });
    return validateCurationApply(result, proof.preview, selectedKey);
  }

  async verify(value, { signal = null } = {}) {
    const selectedId = artifactId(value, "artifactId");
    const result = exactFields(
      await this._applicationClient.invoke("/artifacts/actions", {
        method: "POST",
        body: { action: "verify", artifact_id: selectedId },
        timeoutMs: this._requestTimeoutMs,
        signal: optionalSignal(signal)
      }),
      ["verified", "manifest"],
      "artifact verification"
    );
    if (result.verified !== true) fail("artifact verification did not prove integrity");
    return Object.freeze({ verified: true, manifest: validateArtifactManifest(result.manifest, selectedId) });
  }

  async validateImage(value, { signal = null } = {}) {
    const selectedId = artifactId(value, "artifactId");
    const result = exactFields(await this._applicationClient.invoke(`/artifacts/${encodeURIComponent(selectedId)}?action=image_validate`, {
      method: "GET",
      timeoutMs: this._requestTimeoutMs, signal: optionalSignal(signal)
    }), ["artifact_id", "sha256", "media_type", "size_bytes", "validation"], "image check");
    if (result.artifact_id !== selectedId || result.sha256 !== selectedId.slice(7)
        || result.validation !== "signature_and_integrity"
        || !["image/png", "image/jpeg", "image/gif", "image/webp", "image/bmp"].includes(result.media_type)) fail("Image check identity or type differs");
    safeInteger(result.size_bytes, "image size", 1, 20 * 1024 * 1024);
    return Object.freeze({ ...result });
  }

  async deleteArtifact(value, { confirmation, signal = null } = {}) {
    const selectedId = artifactId(value, "artifactId");
    const expectedConfirmation = `delete:${selectedId}`;
    if (confirmation !== expectedConfirmation) {
      throw new TypeError(`confirmation must equal ${expectedConfirmation}`);
    }
    const result = exactFields(
      await this._applicationClient.invoke("/artifacts/actions", {
        method: "POST",
        body: { action: "delete", artifact_id: selectedId, confirmation },
        timeoutMs: this._requestTimeoutMs,
        signal: optionalSignal(signal)
      }),
      ["deleted", "artifact_id"],
      "artifact deletion"
    );
    if (result.artifact_id !== selectedId || typeof result.deleted !== "boolean") {
      fail("artifact deletion response crossed identity");
    }
    return Object.freeze({ deleted: result.deleted, artifactId: selectedId });
  }

  // Omni output archive, adapted: one verified ZIP artifact of selected items.
  async exportBundle({ artifactIds, name = null, maxTotalBytes = null, signal = null } = {}) {
    const selected = artifactList(artifactIds, "artifactIds", MAX_EXPORT_MEMBERS);
    const body = { action: "export_bundle", artifact_ids: selected };
    if (maxTotalBytes !== null) {
      if (!Number.isSafeInteger(maxTotalBytes) || maxTotalBytes < 1 || maxTotalBytes > MAX_EXPORT_BYTES) throw new TypeError("maxTotalBytes is out of range");
      body.max_total_bytes = maxTotalBytes;
    }
    if (name !== null) {
      if (typeof name !== "string" || !name.trim() || name.length > 200) throw new TypeError("name must be 1 to 200 characters");
      body.name = name;
    }
    const result = exactFields(
      await this._applicationClient.invoke("/artifacts/actions", {
        method: "POST", body, timeoutMs: Math.max(this._requestTimeoutMs, ARCHIVE_TIMEOUT_MS), signal: optionalSignal(signal)
      }),
      ["artifact", "file_name", "member_count", "member_bytes", "members"],
      "export bundle"
    );
    const bundle = validateArtifactManifest(result.artifact, result.artifact?.artifact_id);
    if (bundle.media_type !== "application/zip") fail("export bundle is not a ZIP artifact");
    if (typeof result.file_name !== "string" || !/^[^/\\"]{1,124}\.zip$/i.test(result.file_name)) fail("export bundle name is invalid");
    safeInteger(result.member_bytes, "export bundle bytes");
    if (result.member_count !== selected.length || !Array.isArray(result.members) || result.members.length !== selected.length) {
      fail("export bundle membership differs from the request");
    }
    let memberBytes = 0;
    result.members.forEach((member, index) => {
      exactFields(member, ["name", "artifact_id", "sha256", "media_type", "size_bytes"], "export bundle member");
      if (member.artifact_id !== selected[index] || member.sha256 !== selected[index].slice(7)) fail("export bundle member identity differs");
      memberBytes += safeInteger(member.size_bytes, "export member size", 1);
    });
    if (memberBytes !== result.member_bytes) fail("export bundle total differs from its members");
    return Object.freeze({ bundle, fileName: result.file_name, memberCount: result.member_count, memberBytes: result.member_bytes });
  }

  async stagingPreview({ signal = null } = {}) {
    const value = exactFields(await this._applicationClient.invoke("/artifacts/actions", {
      method: "POST", body: { action: "staging_preview" }, signal: optionalSignal(signal),
      timeoutMs: Math.max(this._requestTimeoutMs, 15000)
    }), ["schema_version", "review_sha256", "candidate_count", "reclaimable_bytes", "active_imports", "unreviewed_entries", "mutates", "automatic_deletion"], "interrupted imports");
    if (value.schema_version !== 1 || value.mutates !== false || value.automatic_deletion !== false || typeof value.review_sha256 !== "string" || !SHA256.test(value.review_sha256)) fail("Invalid import review");
    safeInteger(value.candidate_count, "interrupted imports", 0, 128);
    safeInteger(value.reclaimable_bytes, "reclaimable bytes");
    safeInteger(value.active_imports, "active imports", 0, 1024);
    safeInteger(value.unreviewed_entries, "unreviewed entries", 0, 1024);
    return value;
  }

  async stagingClear({ reviewSha256, signal = null } = {}) {
    if (typeof reviewSha256 !== "string" || !SHA256.test(reviewSha256)) throw new TypeError("Inspect interrupted imports first");
    const value = exactFields(await this._applicationClient.invoke("/artifacts/actions", {
      method: "POST", body: { action: "staging_clear", review_sha256: reviewSha256 }, signal: optionalSignal(signal),
      timeoutMs: Math.max(this._requestTimeoutMs, 15000)
    }), ["schema_version", "review_sha256", "deleted_count", "freed_bytes", "owners_removed", "mutates"], "import cleanup");
    if (value.schema_version !== 1 || value.review_sha256 !== reviewSha256 || value.mutates !== true) fail("Import cleanup identity differs");
    safeInteger(value.owners_removed, "owners removed", 1, 128);
    safeInteger(value.deleted_count, "files removed", 0, value.owners_removed);
    safeInteger(value.freed_bytes, "freed bytes");
    return value;
  }

  // Omni prune, adapted: preview unreferenced library media / old export bundles.
  async storageCategories({ signal = null } = {}) {
    const value = exactFields(await this._applicationClient.invoke("/artifacts/actions", {
      method: "POST", body: { action: "storage_categories" }, timeoutMs: Math.max(this._requestTimeoutMs, ARCHIVE_TIMEOUT_MS), signal: optionalSignal(signal)
    }), ["schema_version", "artifact_inventory_revision", "media_count", "media_total_bytes", "categories", "mutates", "scan_complete", "budget_kind", "automatic_deletion"], "storage categories");
    const expected = new Set(["image", "audio", "video", "browser", "exports"]);
    if (value.schema_version !== 1 || value.mutates !== false || value.scan_complete !== true || value.automatic_deletion !== false || value.budget_kind !== "explicit_cleanup_target" || !Array.isArray(value.categories) || value.categories.length !== 5) fail("Invalid storage category inventory");
    let bytes = 0, count = 0;
    for (const row of value.categories) {
      exactFields(row, ["id", "title", "count", "bytes", "protected_bytes", "reclaimable_bytes"], "storage category");
      if (!expected.delete(row.id) || typeof row.title !== "string" || row.title.length > 80) fail("Invalid storage category identity");
      for (const key of ["count", "bytes", "protected_bytes", "reclaimable_bytes"]) safeInteger(row[key], key);
      if (row.protected_bytes + row.reclaimable_bytes !== row.bytes) fail("Storage category totals differ");
      bytes += row.bytes; count += row.count;
    }
    safeInteger(value.artifact_inventory_revision, "inventory revision");
    if (value.media_count !== count || value.media_total_bytes !== bytes) fail("Storage inventory totals differ");
    return value;
  }

  async retentionPreview({ olderThanDays = null, maxTotalGb = null, category = "all", signal = null } = {}) {
    const body = { action: "retention_preview" };
    if (!["all", "image", "audio", "video", "browser", "exports"].includes(category)) throw new TypeError("Choose a valid storage category");
    if (category !== "all") body.category = category;
    for (const [value, field, maximum] of [[olderThanDays, "older_than_days", 36500], [maxTotalGb, "max_total_gb", 3650000]]) {
      if (value === null) continue;
      if (typeof value !== "number" || !Number.isFinite(value) || value < 0 || value > maximum) throw new TypeError(`${field} is out of range`);
      body[field] = value;
    }
    if (!("older_than_days" in body) && !("max_total_gb" in body)) throw new TypeError("Choose an age, a size budget or both");
    const plan = exactFields(
      await this._applicationClient.invoke("/artifacts/actions", {
        method: "POST", body, timeoutMs: Math.max(this._requestTimeoutMs, ARCHIVE_TIMEOUT_MS), signal: optionalSignal(signal)
      }),
      ["schema_version", "artifact_inventory_revision", "criteria", "media_count", "media_total_bytes", "candidates",
        "candidate_bytes", "total_after_bytes", "kept", "truncated", "within_budget_after", "mutates"],
      "retention preview"
    );
    if (plan.schema_version !== 1 || plan.mutates !== false || typeof plan.truncated !== "boolean" || typeof plan.within_budget_after !== "boolean") fail("retention preview truth is invalid");
    exactFields(plan.criteria, ["older_than_days", "max_total_gb", ...(category === "all" ? [] : ["category"])], "retention criteria");
    if ((plan.criteria.category ?? "all") !== category) fail("Retention category differs from the request");
    if (plan.criteria.older_than_days !== olderThanDays || plan.criteria.max_total_gb !== maxTotalGb) fail("retention criteria differ from the request");
    exactFields(plan.kept, ["referenced", "lineage_parent"], "retention protected counts");
    const kept = safeInteger(plan.kept.referenced, "referenced count") + safeInteger(plan.kept.lineage_parent, "lineage parent count");
    for (const field of ["artifact_inventory_revision", "media_count", "media_total_bytes", "candidate_bytes", "total_after_bytes"]) {
      safeInteger(plan[field], `retention ${field}`);
    }
    if (!Array.isArray(plan.candidates) || plan.candidates.length > MAX_RETENTION_ITEMS) fail("retention candidates are invalid");
    let bytes = 0;
    const identities = new Set();
    plan.candidates.forEach((item) => {
      exactFields(item, ["artifact_id", "size_bytes", "created_at_ns", "media_type", "reason", ...(Object.hasOwn(item,"display_name")?["display_name"]:[])], "retention candidate");
      if (item.display_name != null && (typeof item.display_name !== "string" || item.display_name.length>2048)) fail("Retention item name is invalid");
      artifactId(item.artifact_id, "retention candidate");
      if (identities.has(item.artifact_id)) fail("retention contains duplicate candidates");
      identities.add(item.artifact_id);
      positiveJsonInteger(item.created_at_ns, "retention timestamp");
      bytes += safeInteger(item.size_bytes, "retention candidate size", 1);
      if (!["older_than", "max_total"].includes(item.reason)) fail("retention candidate reason is invalid");
    });
    if (bytes !== plan.candidate_bytes || bytes + plan.total_after_bytes !== plan.media_total_bytes || kept + plan.candidates.length > plan.media_count) fail("retention candidate total differs");
    return plan;
  }

  async retentionApply({ artifactIds, signal = null } = {}) {
    const selected = artifactList(artifactIds, "artifactIds", MAX_RETENTION_ITEMS);
    const answer = await this._applicationClient.invoke("/artifacts/actions", {
      method: "POST", body: { action: "retention_apply", artifact_ids: selected },
      timeoutMs: Math.max(this._requestTimeoutMs, ARCHIVE_TIMEOUT_MS), signal: optionalSignal(signal)
    });
    // give_back: the server's offer to give the freed space back to Windows, present only when it is worth it.
    const result = exactFields(answer,
      ["schema_version", "results", "deleted_count", "freed_bytes", ...(answer && typeof answer === "object" && "give_back" in answer ? ["give_back"] : [])],
      "retention apply"
    );
    if ("give_back" in result && (result.give_back === null || typeof result.give_back !== "object" || typeof result.give_back.words !== "string")) fail("retention give-back note is invalid");
    if (result.schema_version !== 1 || !Array.isArray(result.results) || result.results.length !== selected.length) fail("retention results are incomplete");
    let freedBytes = 0;
    result.results.forEach((item, index) => {
      exactFields(item, ["artifact_id", "deleted", "reason", ...(item.deleted ? ["size_bytes"] : [])], "retention result");
      if (item.artifact_id !== selected[index] || typeof item.deleted !== "boolean" || !RETENTION_REASONS.includes(item.reason) ||
          item.deleted !== (item.reason === "deleted")) {
        fail("retention result truth differs");
      }
      if (item.deleted) freedBytes += safeInteger(item.size_bytes, "deleted artifact size", 1);
    });
    if (safeInteger(result.deleted_count, "retention deleted count") !== result.results.filter((item) => item.deleted).length) {
      fail("retention deleted count differs");
    }
    if (safeInteger(result.freed_bytes, "retention freed bytes") !== freedBytes) fail("retention freed bytes differ");
    return result;
  }

  nativeContentPath(value) {
    return nativeArtifactContentPath(value);
  }
}
