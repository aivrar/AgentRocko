"use strict";

import { validateOperationSection } from "./work-view-model.js";

import {
  OPERATIONS_SUPPLEMENTAL_PROVIDERS,
  OPERATIONS_VIEW_LIMITS,
  OperationsViewModelError,
  validateHostResources,
  validateOperationReadResult,
  validateOperationsSupplementalSnapshot,
  validateOrchestratorInboxResponse,
  validateSanitizedLogResponse,
  buildLogsQuery,
  validateLogsAnswer
} from "./operations-view-model.js";

const OPAQUE_ID = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$/;
const MAILBOX_ID = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$/;
const PROVIDER_ID = /^[a-z][a-z0-9._-]{0,127}$/;
const LOG_IDENTIFIER = /^[a-z0-9][a-z0-9._-]{0,127}$/;
const SUPPLEMENTAL_PROVIDERS = new Set(OPERATIONS_SUPPLEMENTAL_PROVIDERS);
const DEFAULT_TIMEOUT_MS = 5000;
const MAX_TIMEOUT_MS = 15 * 60 * 1000;

export const OPERATIONS_CLIENT_LIMITS = Object.freeze({
  maximumOperationEvents: OPERATIONS_VIEW_LIMITS.maxOperationEvents,
  maximumSupplementalItems: OPERATIONS_VIEW_LIMITS.maxSupplementalItems,
  maximumLogs: OPERATIONS_VIEW_LIMITS.maxLogs,
  maximumInboxMessages: OPERATIONS_VIEW_LIMITS.maxInboxMessages,
  maximumTimeoutMs: MAX_TIMEOUT_MS
});

export class OperationsClientError extends Error {
  constructor(message, { code = "operations.client_invalid_response", cause = null } = {}) {
    super(message, cause === null ? undefined : { cause });
    this.name = "OperationsClientError";
    this.code = code;
  }
}

function boundedInteger(value, field, minimum, maximum) {
  if (!Number.isSafeInteger(value) || value < minimum || value > maximum) {
    throw new RangeError(`${field} must be within [${minimum}, ${maximum}]`);
  }
  return value;
}

function identifier(value, field, pattern = OPAQUE_ID) {
  if (typeof value !== "string" || !pattern.test(value)) throw new TypeError(`${field} is invalid`);
  return value;
}

function optionalSignal(value) {
  if (value === null) return null;
  if (
    typeof value !== "object" || typeof value.aborted !== "boolean" ||
    typeof value.addEventListener !== "function" || typeof value.removeEventListener !== "function"
  ) throw new TypeError("signal must be an AbortSignal or null");
  return value;
}

function assertApplicationClient(client) {
  if (!client || typeof client.invoke !== "function") throw new TypeError("applicationClient must provide invoke()");
}

function checkedResponse(validate, message) {
  try {
    return validate();
  } catch (cause) {
    if (!(cause instanceof OperationsViewModelError)) throw cause;
    throw new OperationsClientError(message, { cause });
  }
}

export class OperationsClient {
  constructor(applicationClient, { requestTimeoutMs = DEFAULT_TIMEOUT_MS, inventoryRequestTimeoutMs = 15000 } = {}) {
    assertApplicationClient(applicationClient);
    this._applicationClient = applicationClient;
    this._requestTimeoutMs = boundedInteger(requestTimeoutMs, "requestTimeoutMs", 1, MAX_TIMEOUT_MS);
    this._inventoryRequestTimeoutMs = boundedInteger(inventoryRequestTimeoutMs, "inventoryRequestTimeoutMs", 1, MAX_TIMEOUT_MS);
  }

  async readInventory({ afterOperationId = null, limit = 25, signal = null } = {}) {
    const cursor = afterOperationId === null ? null : identifier(afterOperationId, "afterOperationId");
    const selectedLimit = boundedInteger(limit, "limit", 1, 99);
    const selectedSignal = optionalSignal(signal);
    const query = new URLSearchParams({
      operations_limit: String(selectedLimit),
      artifacts_limit: "1",
      supplemental_limit: "1",
      supplemental_provider: "optional-components"
    });
    if (cursor !== null) query.set("operations_after", cursor);
    const result = await this._applicationClient.invoke(`/product/state?${query}`, {
      timeoutMs: this._inventoryRequestTimeoutMs,
      signal: selectedSignal
    });
    try {
      const section = validateOperationSection(result.operations, selectedLimit);
      const page = section.page;
      if (page.after_operation_id !== cursor) {
        throw new TypeError("Inventory cursor does not match the request");
      }
      if (page.has_more && (
        typeof page.next_operation_id !== "string" ||
        (cursor !== null && page.next_operation_id <= cursor)
      )) {
        throw new TypeError("Inventory cursor does not advance");
      }
      return section;
    } catch (cause) {
      throw new OperationsClientError("Invalid operation inventory response", { cause });
    }
  }

  async readOperation(
    operationId,
    { afterCursor = 0, limit = OPERATIONS_VIEW_LIMITS.maxOperationEvents,
      generation = null, signal = null } = {}
  ) {
    identifier(operationId, "operationId");
    const selectedAfter = boundedInteger(afterCursor, "afterCursor", 0, Number.MAX_SAFE_INTEGER);
    const selectedLimit = boundedInteger(limit, "limit", 1, OPERATIONS_VIEW_LIMITS.maxOperationEvents);
    if (generation !== null) identifier(generation, "generation");
    const selectedSignal = optionalSignal(signal);
    const query = new URLSearchParams();
    query.set("after_cursor", String(selectedAfter));
    query.set("limit", String(selectedLimit));
    if (generation !== null) query.set("generation", generation);
    const result = await this._applicationClient.invoke(
      `/operations/${encodeURIComponent(operationId)}?${query.toString()}`,
      { timeoutMs: this._requestTimeoutMs, signal: selectedSignal }
    );
    return checkedResponse(
      () => validateOperationReadResult(result, {
        operationId,
        afterCursor: selectedAfter,
        limit: selectedLimit,
        generation
      }),
      "Operation read response is invalid"
    );
  }

  async readSupplemental(
    providerId,
    { afterItemId = null, limit = 25, signal = null, poll = false } = {}  // poll2: true for a timer's read only.
  ) {
    identifier(providerId, "providerId", PROVIDER_ID);
    if (!SUPPLEMENTAL_PROVIDERS.has(providerId)) throw new TypeError("providerId is not an Operations provider");
    if (afterItemId !== null) identifier(afterItemId, "afterItemId");
    const selectedLimit = boundedInteger(limit, "limit", 1, OPERATIONS_VIEW_LIMITS.maxSupplementalItems);
    const selectedSignal = optionalSignal(signal);
    const query = new URLSearchParams();
    query.set("provider_id", providerId);
    if (afterItemId !== null) query.set("after_item_id", afterItemId);
    query.set("limit", String(selectedLimit));
    const result = await this._applicationClient.invoke(
      `/product/state/supplemental?${query.toString()}`,
      { timeoutMs: this._requestTimeoutMs, signal: selectedSignal, poll: poll === true }
    );
    return checkedResponse(
      () => validateOperationsSupplementalSnapshot(result, {
        providerId,
        afterItemId,
        limit: selectedLimit
      }),
      "Operations supplemental response is invalid"
    );
  }

  async readLogs({ limit = OPERATIONS_VIEW_LIMITS.maxLogs, eventType = null, requestId = null, includeArchives = false, signal = null } = {}) {
    const selectedLimit = boundedInteger(limit, "limit", 1, OPERATIONS_VIEW_LIMITS.maxLogs);
    if (requestId !== null) identifier(requestId, "requestId");
    if (typeof includeArchives !== "boolean") throw new TypeError("includeArchives must be a boolean");
    if (eventType !== null) identifier(eventType, "eventType", LOG_IDENTIFIER);
    const selectedSignal = optionalSignal(signal);
    const query = new URLSearchParams();
    query.set("action", "logs");
    query.set("limit", String(selectedLimit));
    query.set("include_archives", String(includeArchives));
    if (eventType !== null) query.set("event_type", eventType);
    if (requestId !== null) query.set("correlation", JSON.stringify({ request_id: requestId }));
    const result = await this._applicationClient.invoke(
      `/observability?${query.toString()}`,
      { timeoutMs: includeArchives ? Math.max(30000, this._requestTimeoutMs) : this._requestTimeoutMs, signal: selectedSignal }
    );
    const validated = checkedResponse(
      () => validateSanitizedLogResponse(result, { limit: selectedLimit, eventType }),
      "Sanitized log response is invalid"
    );
    if (requestId !== null && validated.records.some((row) => row.correlation.request_id !== requestId))
      throw new OperationsClientError("Log response crossed the requested identity");
    return validated;
  }

  /** lf1 (Step 1 slice 4): one logs.read question from the log dashboard's filters (see buildLogsQuery), answered
   * through the search index; a filter it can't send is refused before the call (LogQueryError). */
  // poll1: poll is true only for the Logs page's auto refresh (a timer's read).
  async searchLogs(filters, { action = "records", limit = undefined, sinceNs = null, untilNs = null, signal = null,
    poll = false } = {}) {
    const query = buildLogsQuery(filters, { action, sinceNs, untilNs, ...(limit === undefined ? {} : { limit }) });
    const result = await this._applicationClient.invoke(`/logs?${query}`, {
      timeoutMs: Math.max(30000, this._requestTimeoutMs), signal: optionalSignal(signal), poll: poll === true
    });
    return checkedResponse(() => validateLogsAnswer(result, action), "Log answer is invalid");
  }

  async readHarnessStorage({ signal = null } = {}) {
    const result = await this._applicationClient.invoke("/orchestrators?action=storage", {
      timeoutMs: this._requestTimeoutMs, signal: optionalSignal(signal)
    });
    try {
      if (result?.schema_version !== 1 || !result.graph || !result.artifacts) throw new TypeError("Invalid harness storage response");
      const { graph, artifacts } = result;
      for (const [data, fields, maximum] of [
        [graph, ["events", "max_events", "capsules", "max_capsules", "archived_capsules"], 1000000],
        [artifacts, ["reserved_bytes", "max_bytes", "metadata_max_bytes", "journal_max_bytes"], 16 * 1024 ** 3],
        [artifacts, ["reserved_files", "max_files"], 100000]
      ]) {
        for (const field of fields) boundedInteger(data[field], field, field.startsWith("max_") ? 1 : 0, maximum);
      }
      for (const data of [graph, artifacts]) {
        if (!["normal", "warning", "exhausted"].includes(data.pressure) || data.automatic_deletion !== false) throw new TypeError("Invalid harness retention policy");
      }
      // Wave 18: archived capsules no longer use active capsule slots, so the server may report false here.
      if (typeof graph.archived_capsules_count_toward_limit !== "boolean" || graph.full_history_verification !== true ||
          artifacts.accounting !== "conservative_reservations") throw new TypeError("Invalid harness accounting policy");
      return Object.freeze({ graph: Object.freeze({ ...graph }), artifacts: Object.freeze({ ...artifacts }) });
    } catch (cause) {
      throw new OperationsClientError("Harness storage response is invalid", { cause });
    }
  }

  async retentionPreview({ start = false, signal = null } = {}) {
    // Source283: a read-only storage cleanup preview. start begins a background run; without it this reads status.
    if (typeof start !== "boolean") throw new TypeError("start must be boolean");
    const result = await this._applicationClient.invoke(`/orchestrators?action=retention_preview${start ? "&start=true" : ""}`, {
      timeoutMs: this._requestTimeoutMs, signal: optionalSignal(signal)
    });
    try {
      if (result?.schema_version !== 1 || typeof result.running !== "boolean") throw new TypeError("Invalid preview status");
      if (result.error !== null && typeof result.error !== "string") throw new TypeError("Invalid preview error");
      if (result.error !== null) boundedInteger(result.failed_at_ms, "failed_at_ms", 0, Number.MAX_SAFE_INTEGER);
      const last = result.last;
      if (last !== null) {
        if (last?.schema_version !== 1 || last.mutates !== false || !["complete", "incomplete"].includes(last.status) ||
            !Array.isArray(last.copies) || !Array.isArray(last.incomplete_reasons)) throw new TypeError("Invalid preview");
        // A partial count is never a total: only a complete preview carries orphan totals.
        if ((last.status === "complete") !== (last.orphans !== null)) throw new TypeError("Invalid preview totals");
        boundedInteger(last.started_at_ms, "started_at_ms", 0, Number.MAX_SAFE_INTEGER);
        boundedInteger(last.copies_bytes, "copies_bytes", 0, Number.MAX_SAFE_INTEGER);
        if (typeof last.seconds !== "number" || !Number.isFinite(last.seconds) || last.seconds < 0) throw new TypeError("Invalid preview duration");
        if (last.orphans !== null && !["partial", "every folder"].includes(last.orphans.scope)) throw new TypeError("Invalid preview scope");
        if (!Array.isArray(last.not_read) || !Array.isArray(last.never_read)) throw new TypeError("Invalid preview lists");
        if (last.orphans !== null) for (const field of ["count", "bytes", "files", "rows"]) {
          boundedInteger(last.orphans[field], field, 0, Number.MAX_SAFE_INTEGER);
        }
        for (const copy of last.copies) {
          if (typeof copy?.path !== "string") throw new TypeError("Invalid preview copy");
          boundedInteger(copy.bytes, "bytes", 0, Number.MAX_SAFE_INTEGER);
        }
        // storage1: the place lists are optional (an older server sends none); each row is named.
        for (const field of ["folders", "not_recognised", "leftovers", "loose_files"]) {
          if (last[field] !== undefined && (!Array.isArray(last[field]) ||
              last[field].some((row) => typeof row?.name !== "string" || typeof row.what !== "string"))) {
            throw new TypeError("Invalid preview places");
          }
        }
      }
      return Object.freeze({ ...result });
    } catch (cause) {
      throw new OperationsClientError("Storage cleanup preview response is invalid", { cause });
    }
  }

  async readTelemetryStorage({ signal = null } = {}) {
    const result = await this._applicationClient.invoke("/observability?action=storage", {
      timeoutMs: this._requestTimeoutMs, signal: optionalSignal(signal)
    });
    try {
      const storage = result?.storage;
      if (result?.schema_version !== 1 || !storage || typeof storage !== "object") {
        throw new TypeError("Telemetry storage response is invalid");
      }
      for (const field of ["database_bytes", "max_database_bytes", "active_segment_bytes", "max_segment_bytes"]) {
        boundedInteger(storage[field], field, field.startsWith("max_") ? 1 : 0, 16 * 1024 ** 3);
      }
      boundedInteger(storage.segment_count, "segment_count", 1, 8);
      boundedInteger(storage.max_segments, "max_segments", 1, 8);
      boundedInteger(storage.max_events, "max_events", 1, 10000000);
      boundedInteger(storage.active_events_upper_bound, "active_events_upper_bound", 0, Number.MAX_SAFE_INTEGER);
      if (!new Set(["normal", "warning", "exhausted"]).has(storage.capacity_pressure) ||
          !new Set(["fail_closed_at_bound", "bounded_segments_preserve_history"]).has(storage.retention_mode) ||
          storage.automatic_deletion !== false || storage.event_limit_scope !== "per_segment" ||
          typeof storage.next_append_may_roll_over !== "boolean") {
        throw new TypeError("Telemetry retention policy is invalid");
      }
      return Object.freeze({ ...storage });
    } catch (cause) {
      throw new OperationsClientError("Telemetry storage response is invalid", { cause });
    }
  }

  async readHostResources({ signal = null, poll = false } = {}) {  // poll2: true for a timer's read only.
    const selectedSignal = optionalSignal(signal);
    const result = await this._applicationClient.invoke(
      "/resources?action=host",
      { timeoutMs: this._requestTimeoutMs, signal: selectedSignal, poll: poll === true }
    );
    return checkedResponse(
      () => validateHostResources(result),
      "Host resource response is invalid"
    );
  }

  async readInbox(
    capsuleId,
    { beforeSequence = null, limit = 50, signal = null, poll = false } = {}  // poll2: true for a timer's read only.
  ) {
    identifier(capsuleId, "capsuleId", MAILBOX_ID);
    if (beforeSequence !== null) boundedInteger(beforeSequence, "beforeSequence", 1, Number.MAX_SAFE_INTEGER);
    const selectedLimit = boundedInteger(limit, "limit", 1, OPERATIONS_VIEW_LIMITS.maxInboxMessages);
    const selectedSignal = optionalSignal(signal);
    const query = new URLSearchParams();
    query.set("action", "inbox");
    query.set("capsule_id", capsuleId);
    query.set("limit", String(selectedLimit));
    if (beforeSequence !== null) query.set("before_sequence", String(beforeSequence));
    const result = await this._applicationClient.invoke(
      `/orchestrators?${query.toString()}`,
      { timeoutMs: this._requestTimeoutMs, signal: selectedSignal, poll: poll === true }
    );
    return checkedResponse(
      () => validateOrchestratorInboxResponse(result, {
        capsuleId,
        beforeSequence,
        limit: selectedLimit
      }),
      "Orchestrator Inbox response is invalid"
    );
  }
}
