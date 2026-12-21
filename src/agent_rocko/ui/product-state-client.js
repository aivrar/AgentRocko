"use strict";

import { RecursivePollScheduler } from "./poll-scheduler.js";
import {
  validateCapsuleSummary,
  validateOperationSection
} from "./work-view-model.js";

const PRODUCT_STATE_PATH = "/product/state";
const PRODUCT_STATE_SUPPLEMENTAL_PATH = "/product/state/supplemental";
const MIN_PAGE_LIMIT = 1;
const MAX_PAGE_LIMIT = 99;
const DEFAULT_PAGE_LIMIT = 25;
const MAX_SUBSCRIBERS = 256;
const MAX_SUPPLEMENTAL_READS = 8;
const MAX_PRODUCT_STREAM_BYTES = 8 * 1024 * 1024;
const PROVIDER_ID = /^[a-z][a-z0-9._-]{0,127}$/;
const OPAQUE_ID = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$/;
const STREAM_UNAVAILABLE_CODES = new Set([
  "capability.streaming_unsupported",
  "ui.route_not_found",
  "ui.stream_accept_required"
]);

function boundedInteger(value, name, minimum, maximum) {
  if (!Number.isSafeInteger(value) || value < minimum || value > maximum) {
    throw new RangeError(`${name} must be within [${minimum}, ${maximum}]`);
  }
  return value;
}

function assertApplicationClient(client) {
  if (!client || typeof client.invoke !== "function") {
    throw new TypeError("applicationClient must provide invoke()");
  }
}

function assertSupplementalSection(section, providerId, requestedLimit, errorCode) {
  if (
    !section ||
    typeof section !== "object" ||
    Array.isArray(section) ||
    section.provider_id !== providerId ||
    !section.page ||
    typeof section.page !== "object" ||
    section.page.requested_limit !== requestedLimit ||
    typeof section.page.has_more !== "boolean" ||
    (section.page.after_item_id !== null && (typeof section.page.after_item_id !== "string" || !OPAQUE_ID.test(section.page.after_item_id))) ||
    (section.page.next_item_id !== null && (typeof section.page.next_item_id !== "string" || !OPAQUE_ID.test(section.page.next_item_id))) ||
    !Array.isArray(section.items) ||
    section.items.length > requestedLimit ||
    !Number.isSafeInteger(section.omitted_item_count) ||
    section.omitted_item_count < 0 ||
    section.omitted_item_count > requestedLimit
  ) {
    throw new ProductStateClientError("Product-state supplemental section is invalid", {
      code: errorCode
    });
  }
  const itemIds = section.items.map((item) => item?.item_id);
  const expectedNext = itemIds.length > 0
    ? itemIds[itemIds.length - 1]
    : section.page.after_item_id;
  if (
    itemIds.some((itemId) => typeof itemId !== "string" || !OPAQUE_ID.test(itemId)) ||
    itemIds.some((itemId, index) => index > 0 && itemIds[index - 1] >= itemId) ||
    section.items.length + section.omitted_item_count > requestedLimit ||
    section.page.next_item_id !== expectedNext
  ) {
    throw new ProductStateClientError("Product-state supplemental page cursor is invalid", {
      code: errorCode
    });
  }
  if (providerId === "orchestrator-graph") {
    try {
      for (const item of section.items) {
        if (item?.entity_kind === "capsule") validateCapsuleSummary(item);
      }
    } catch (cause) {
      throw new ProductStateClientError("Orchestrator capsule summary is invalid", {
        code: errorCode,
        cause
      });
    }
  }
  return section;
}

function assertSnapshot(snapshot, requestedLimit, requestedProvider) {
  if (
    !snapshot ||
    typeof snapshot !== "object" ||
    snapshot.schema_version !== 1 ||
    !snapshot.collection ||
    typeof snapshot.collection !== "object" ||
    !Number.isInteger(snapshot.collection.started_at_ns) ||
    snapshot.collection.started_at_ns < 1 ||
    !Number.isInteger(snapshot.collection.completed_at_ns) ||
    snapshot.collection.completed_at_ns < snapshot.collection.started_at_ns ||
    snapshot.collection.cross_provider_atomic !== false ||
    !snapshot.health ||
    typeof snapshot.health !== "object" ||
    !snapshot.operations ||
    typeof snapshot.operations !== "object" ||
    snapshot.operations.provider_id !== "product-operation-directory" ||
    snapshot.operations.page?.requested_limit !== requestedLimit ||
    !Array.isArray(snapshot.operations.operations) ||
    snapshot.operations.operations.length > requestedLimit ||
    !snapshot.artifacts ||
    typeof snapshot.artifacts !== "object" ||
    snapshot.artifacts.provider_id !== "product-artifact-store" ||
    snapshot.artifacts.page?.requested_limit !== requestedLimit ||
    !Array.isArray(snapshot.artifacts.artifacts) ||
    snapshot.artifacts.artifacts.length > requestedLimit ||
    !snapshot.supplemental ||
    typeof snapshot.supplemental !== "object" ||
    Array.isArray(snapshot.supplemental) ||
    Object.keys(snapshot.supplemental).length > 128 ||
    !snapshot.vector_watermark ||
    typeof snapshot.vector_watermark !== "object" ||
    !Array.isArray(snapshot.vector_watermark.providers) ||
    snapshot.vector_watermark.providers.length > 130
  ) {
    throw new ProductStateClientError("Product-state snapshot is invalid", {
      code: "product_state.client_invalid_snapshot"
    });
  }
  try {
    validateOperationSection(snapshot.operations, requestedLimit);
  } catch (cause) {
    throw new ProductStateClientError("Product-state operation section is invalid", {
      code: "product_state.client_invalid_snapshot",
      cause
    });
  }
  const providerIds = Object.keys(snapshot.supplemental);
  if (
    requestedProvider !== null &&
    (providerIds.length !== 1 || providerIds[0] !== requestedProvider)
  ) {
    throw new ProductStateClientError("Product-state snapshot crossed its provider target", {
      code: "product_state.client_invalid_snapshot"
    });
  }
  for (const providerId of providerIds) {
    if (!PROVIDER_ID.test(providerId)) {
      throw new ProductStateClientError("Product-state provider identity is invalid", {
        code: "product_state.client_invalid_snapshot"
      });
    }
    assertSupplementalSection(
      snapshot.supplemental[providerId],
      providerId,
      requestedLimit,
      "product_state.client_invalid_snapshot"
    );
  }
  return snapshot;
}

function assertSupplementalSnapshot(snapshot, providerId, requestedLimit) {
  if (
    !snapshot ||
    typeof snapshot !== "object" ||
    snapshot.schema_version !== 1 ||
    !Number.isInteger(snapshot.collection_started_at_ns) ||
    snapshot.collection_started_at_ns < 1 ||
    !Number.isInteger(snapshot.collection_completed_at_ns) ||
    snapshot.collection_completed_at_ns < snapshot.collection_started_at_ns ||
    !snapshot.section ||
    typeof snapshot.section !== "object"
  ) {
    throw new ProductStateClientError("Supplemental product-state page is invalid", {
      code: "product_state.client_invalid_supplemental"
    });
  }
  assertSupplementalSection(
    snapshot.section,
    providerId,
    requestedLimit,
    "product_state.client_invalid_supplemental"
  );
  return snapshot;
}

function productStatePath(pageLimit, supplementalProvider) {
  const query = new URLSearchParams();
  query.set("operations_limit", String(pageLimit));
  query.set("artifacts_limit", String(pageLimit));
  query.set("supplemental_limit", String(pageLimit));
  if (supplementalProvider !== null) {
    query.set("supplemental_provider", supplementalProvider);
  }
  return `${PRODUCT_STATE_PATH}?${query.toString()}`;
}

function supplementalPath(providerId, afterItemId, limit) {
  if (typeof providerId !== "string" || !PROVIDER_ID.test(providerId)) {
    throw new TypeError("providerId is invalid");
  }
  if (afterItemId !== null && (typeof afterItemId !== "string" || !OPAQUE_ID.test(afterItemId))) {
    throw new TypeError("afterItemId is invalid");
  }
  const query = new URLSearchParams();
  query.set("provider_id", providerId);
  if (afterItemId !== null) query.set("after_item_id", afterItemId);
  query.set("limit", String(limit));
  return `${PRODUCT_STATE_SUPPLEMENTAL_PATH}?${query.toString()}`;
}

function linkAbortController(externalSignal) {
  const controller = new AbortController();
  const relay = () => controller.abort();
  if (externalSignal?.aborted) controller.abort();
  else externalSignal?.addEventListener("abort", relay, { once: true });
  return {
    controller,
    unlink: () => externalSignal?.removeEventListener("abort", relay)
  };
}

function isExplicitStreamUnavailable(error) {
  return Boolean(
    STREAM_UNAVAILABLE_CODES.has(error?.code) ||
    [404, 405, 406, 501].includes(error?.status)
  );
}

export class ProductStateClientError extends Error {
  constructor(message, { code = "product_state.client_error", cause = null } = {}) {
    super(message, cause === null ? undefined : { cause });
    this.name = "ProductStateClientError";
    this.code = code;
  }
}

export class ProductStateClient {
  constructor(
    applicationClient,
    {
      pageLimit = DEFAULT_PAGE_LIMIT,
      supplementalProvider = "orchestrator-graph",
      requestTimeoutMs = 5000,
      initialRequestTimeoutMs = Math.max(requestTimeoutMs, 15000),
      pollIntervalMs = 10000,
      maximumBackoffMs = 60000,
      maxSubscribers = MAX_SUBSCRIBERS,
      preferStream = true,
      visibilitySource = globalThis.document ?? null,
      now = Date.now,
      onSubscriberError = () => {},
      schedulerFactory = (task, options) => new RecursivePollScheduler(task, options),
      schedulerOptions = {}
    } = {}
  ) {
    assertApplicationClient(applicationClient);
    this._applicationClient = applicationClient;
    this._pageLimit = boundedInteger(pageLimit, "pageLimit", MIN_PAGE_LIMIT, MAX_PAGE_LIMIT);
    if (
      supplementalProvider !== null &&
      (typeof supplementalProvider !== "string" || !PROVIDER_ID.test(supplementalProvider))
    ) {
      throw new TypeError("supplementalProvider is invalid");
    }
    this._supplementalProvider = supplementalProvider;
    this._requestTimeoutMs = boundedInteger(
      requestTimeoutMs,
      "requestTimeoutMs",
      1,
      15 * 60 * 1000
    );
    this._initialRequestTimeoutMs = boundedInteger(
      initialRequestTimeoutMs, "initialRequestTimeoutMs", 1, 15 * 60 * 1000
    );
    this._maxSubscribers = boundedInteger(
      maxSubscribers,
      "maxSubscribers",
      1,
      MAX_SUBSCRIBERS
    );
    if (typeof preferStream !== "boolean") throw new TypeError("preferStream must be boolean");
    if (visibilitySource !== null && typeof visibilitySource.addEventListener !== "function") {
      throw new TypeError("visibilitySource must support event listeners");
    }
    if (typeof now !== "function") throw new TypeError("now must be a function");
    if (typeof onSubscriberError !== "function") {
      throw new TypeError("onSubscriberError must be a function");
    }
    if (typeof schedulerFactory !== "function") throw new TypeError("schedulerFactory must be a function");
    this._visibilitySource = visibilitySource;
    this._now = now;
    this._onSubscriberError = onSubscriberError;
    this._preferStream = preferStream && typeof applicationClient.stream === "function";
    this._streamAvailable = this._preferStream;
    this._state = Object.freeze({
      snapshot: null,
      status: "idle",
      error: null,
      transport: this._streamAvailable ? "finite-sse" : "json-poll",
      updatedAtMs: null,
      polled: false  // poll1: true when the snapshot came from the timer's read, not a caller's refresh().
    });
    this._subscribers = new Map();
    this._nextSubscriberId = 1;
    this._refreshPromise = null;
    this._activeRefresh = null;
    this._supplementalReads = new Map();
    this._epoch = 0;
    this._started = false;
    this._suspended = false;
    this._disposed = false;
    this._visibilityListener = () => {
      if (this._visibilitySource?.hidden) this.suspend();
      else this.resume();
    };
    this._scheduler = schedulerFactory(
      () => this.refresh({ poll: true }),  // Source340a: the timer's reads are marked; a caller's refresh() is not.
      {
        intervalMs: pollIntervalMs,
        maximumBackoffMs,
        onError: () => {},
        ...schedulerOptions
      }
    );
    if (
      !this._scheduler ||
      typeof this._scheduler.start !== "function" ||
      typeof this._scheduler.suspend !== "function" ||
      typeof this._scheduler.resume !== "function" ||
      typeof this._scheduler.dispose !== "function"
    ) {
      throw new TypeError("schedulerFactory returned an invalid scheduler");
    }
  }

  get state() {
    return this._state;
  }

  get disposed() {
    return this._disposed;
  }

  subscribe(selector, listener, { isEqual = Object.is, emitCurrent = true } = {}) {
    this._assertUsable();
    if (typeof selector !== "function") throw new TypeError("selector must be a function");
    if (typeof listener !== "function") throw new TypeError("listener must be a function");
    if (typeof isEqual !== "function") throw new TypeError("isEqual must be a function");
    if (typeof emitCurrent !== "boolean") throw new TypeError("emitCurrent must be boolean");
    if (this._subscribers.size >= this._maxSubscribers) {
      throw new ProductStateClientError("Product-state subscriber limit reached", {
        code: "product_state.client_subscriber_limit"
      });
    }
    const id = this._nextSubscriberId++;
    const selected = selector(this._state);
    const record = { selector, listener, isEqual, selected };
    this._subscribers.set(id, record);
    if (emitCurrent) this._notifyOne(record, selected, undefined);
    let active = true;
    return () => {
      if (!active) return false;
      active = false;
      return this._subscribers.delete(id);
    };
  }

  start() {
    this._assertUsable();
    if (!this._started) {
      this._started = true;
      this._visibilitySource?.addEventListener(
        "visibilitychange",
        this._visibilityListener
      );
    }
    if (this._visibilitySource?.hidden) {
      this.suspend();
      return;
    }
    this._suspended = false;
    this._scheduler.start({ immediate: true });
  }

  suspend() {
    if (this._disposed || this._suspended) return false;
    this._suspended = true;
    this._epoch += 1;
    this._scheduler.suspend();
    this._activeRefresh?.abort();
    this._activeRefresh = null;
    this._refreshPromise = null;
    for (const { controller } of this._supplementalReads.values()) controller.abort();
    this._publish({ status: "suspended", error: this._state.error });
    return true;
  }

  resume() {
    this._assertUsable();
    if (this._visibilitySource?.hidden) return false;
    this._suspended = false;
    this._scheduler.resume({ immediate: true });
    return true;
  }

  refresh({ poll = false } = {}) {
    this._assertUsable();
    if (this._suspended) return Promise.resolve(this._state.snapshot);
    if (this._refreshPromise !== null) return this._refreshPromise;
    const epoch = this._epoch;
    const controller = new AbortController();
    this._activeRefresh = controller;
    this._publish({
      status: this._state.snapshot === null ? "loading" : "refreshing",
      // A retained snapshot does not prove that recovery has succeeded. Keep
      // the last error visible until a successful read replaces it.
      error: this._state.snapshot !== null ? this._state.error : null
    });
    const run = this._readSnapshot(controller.signal, poll === true)
      .then((snapshot) => {
        if (this._disposed || this._suspended || epoch !== this._epoch) {
          return this._state.snapshot;
        }
        assertSnapshot(snapshot, this._pageLimit, this._supplementalProvider);
        this._publish({
          snapshot,
          status: "ready",
          error: null,
          transport: this._streamAvailable ? "finite-sse" : "json-poll",
          updatedAtMs: this._now(),
          polled: poll === true
        });
        return snapshot;
      })
      .catch((error) => {
        if (controller.signal.aborted || this._disposed || epoch !== this._epoch) {
          return this._state.snapshot;
        }
        this._publish({ status: "error", error });
        throw error;
      });
    const tracked = run.finally(() => {
      if (this._activeRefresh === controller) this._activeRefresh = null;
      if (this._refreshPromise === tracked) this._refreshPromise = null;
    });
    this._refreshPromise = tracked;
    return tracked;
  }

  readSupplementalPage(
    providerId,
    { afterItemId = null, limit = this._pageLimit, signal = null, poll = false } = {}
  ) {
    this._assertUsable();
    const selectedLimit = boundedInteger(limit, "limit", MIN_PAGE_LIMIT, MAX_PAGE_LIMIT);
    const path = supplementalPath(providerId, afterItemId, selectedLimit);
    // poll1: a page read for the timer carries the poll marker; a poll and a click never share one request.
    const marked = poll === true;
    const key = marked ? `poll:${path}` : path;
    const existing = this._supplementalReads.get(key);
    if (existing) return existing.promise;
    if (this._supplementalReads.size >= MAX_SUPPLEMENTAL_READS) {
      throw new ProductStateClientError("Supplemental product-state concurrency limit reached", {
        code: "product_state.client_supplemental_limit"
      });
    }
    const { controller, unlink } = linkAbortController(signal);
    const record = { controller, promise: null };
    const promise = this._applicationClient.invoke(path, {
      timeoutMs: this._requestTimeoutMs,
      signal: controller.signal,
      poll: marked
    }).then((snapshot) => assertSupplementalSnapshot(snapshot, providerId, selectedLimit));
    record.promise = promise.finally(() => {
      unlink();
      if (this._supplementalReads.get(key) === record) this._supplementalReads.delete(key);
    });
    this._supplementalReads.set(key, record);
    return record.promise;
  }

  dispose() {
    if (this._disposed) return false;
    this._disposed = true;
    this._epoch += 1;
    this._scheduler.dispose();
    this._visibilitySource?.removeEventListener(
      "visibilitychange",
      this._visibilityListener
    );
    this._activeRefresh?.abort();
    for (const { controller } of this._supplementalReads.values()) controller.abort();
    this._supplementalReads.clear();
    this._subscribers.clear();
    this._state = Object.freeze({
      snapshot: null,
      status: "disposed",
      error: null,
      transport: this._state.transport,
      updatedAtMs: this._state.updatedAtMs
    });
    return true;
  }

  async _readSnapshot(signal, poll = false) {
    const path = productStatePath(this._pageLimit, this._supplementalProvider);
    // Cold inventories need time to open; later reads retain the short deadline.
    const timeoutMs = this._state.snapshot === null
      ? this._initialRequestTimeoutMs : this._requestTimeoutMs;
    if (this._streamAvailable) {
      let snapshot = null;
      try {
        await this._applicationClient.stream(path, {
          timeoutMs,
          signal,
          maxResponseBytes: MAX_PRODUCT_STREAM_BYTES,
          maxEvents: 2,
          poll,
          onEvent: (event) => {
            if (event.eventType !== "product_state.snapshot" || snapshot !== null) {
              throw new ProductStateClientError("Product-state stream event is invalid", {
                code: "product_state.client_invalid_stream"
              });
            }
            snapshot = event.data;
          }
        });
        if (snapshot === null) {
          throw new ProductStateClientError("Product-state stream omitted its snapshot", {
            code: "product_state.client_invalid_stream"
          });
        }
        return snapshot;
      } catch (error) {
        if (!isExplicitStreamUnavailable(error)) throw error;
        this._streamAvailable = false;
      }
    }
    return this._applicationClient.invoke(path, {
      timeoutMs,
      signal,
      poll
    });
  }

  _publish(changes) {
    const previous = this._state;
    // poll2 (Q1): polled is a fact of this one publication, never carried over: only the publication of a timed
    // read's own result says true; refreshing, error, suspended and a person's refresh and its result say false.
    this._state = Object.freeze({ ...previous, ...changes, polled: changes.polled === true });
    for (const record of this._subscribers.values()) {
      let selected;
      try {
        selected = record.selector(this._state);
      } catch (error) {
        this._reportSubscriberError(error);
        continue;
      }
      if (record.isEqual(record.selected, selected)) continue;
      const oldSelected = record.selected;
      record.selected = selected;
      this._notifyOne(record, selected, oldSelected);
    }
  }

  _notifyOne(record, selected, previous) {
    try {
      record.listener(selected, previous);
    } catch (error) {
      this._reportSubscriberError(error);
    }
  }

  _reportSubscriberError(error) {
    try {
      this._onSubscriberError(error);
    } catch (_ignored) {
      // One observer cannot break the shared state client.
    }
  }

  _assertUsable() {
    if (this._disposed) {
      throw new ProductStateClientError("Product-state client is disposed", {
        code: "product_state.client_disposed"
      });
    }
  }
}

export const PRODUCT_STATE_CLIENT_LIMITS = Object.freeze({
  maximumPageLimit: MAX_PAGE_LIMIT,
  maximumSubscribers: MAX_SUBSCRIBERS,
  maximumSupplementalReads: MAX_SUPPLEMENTAL_READS,
  maximumStreamBytes: MAX_PRODUCT_STREAM_BYTES
});
