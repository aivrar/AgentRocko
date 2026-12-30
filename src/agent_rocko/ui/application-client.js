"use strict";

const SESSION_PATH = "/api/ui/session";
const API_PREFIX = "/api/ui/v1";
const UI_MARKER_HEADER = "X-Agent-Rocko-UI-Request";
// Source340a: set only on reads the page's own timers make (a person's click never sets it); AR logs those rows as
// the person chose in Settings (own log, sampled or off). It changes no answer.
const POLL_HEADER = "X-Agent-Rocko-Poll";
const REQUEST_ID_HEADER = "X-Agent-Rocko-Request-Id";
const CSRF_HEADER = "X-Agent-Rocko-CSRF";
const TIMEOUT_HEADER = "X-Agent-Rocko-Timeout-Ms";
const TIME_ZONE_HEADER = "X-Agent-Rocko-Time-Zone";
// The server's UI bundle identity for this start. A change means this page runs code older than the server's.
const UI_REVISION_HEADER = "X-Agent-Rocko-UI-Revision";
const UI_REVISION = /^[0-9a-f]{64}$/i;
export const UI_OUTDATED_SEND_ERROR = "Agent Rocko was updated in the background. Reload this page first, then send your message.";

function requiresCurrentUi(path, method, body) {
  return method === "POST" && (
    (path === "/orchestrators/chat" && ["send", "approve", "decline", "resume_notification"].includes(body?.action ?? "send")) ||
    (path === "/models/fleet" && body?.action === "endpoints.chat_keys")
  );
}
const SESSION_TIMEOUT_MS = 15000;
const DEFAULT_TIMEOUT_MS = 30000;
const MAX_TIMEOUT_MS = 15 * 60 * 1000;
const COMPONENT_DOWNLOAD_TIMEOUT_MS = 30 * 60 * 1000;
const MODEL_LOAD_TIMEOUT_MS = 30 * 60 * 1000;
const CHAT_TURN_TIMEOUT_MS = 35 * 60 * 1000;
const MAX_ACTIVE_REQUESTS = 8;
const MAX_ACTIVE_READ_REQUESTS = 4;
const MAX_QUEUED_READ_REQUESTS = 64;
const MAX_JSON_REQUEST_BYTES = 8 * 1024 * 1024;
const MAX_JSON_RESPONSE_BYTES = 8 * 1024 * 1024;
const MAX_STREAM_EVENT_BYTES = 2 * 1024 * 1024;
const MAX_STREAM_EVENTS = 65_536;
const ALLOWED_METHODS = new Set(["GET", "POST", "PUT", "PATCH", "DELETE"]);

// Invalidate visible workflow views after a successful mutation from any client
// in this page. This is only a refresh hint, never authoritative workflow state.
const workflowChangeListeners = new Set();
export function subscribeWorkflowChanges(listener) {
  if (typeof listener !== "function") throw new TypeError("Workflow listener must be a function");
  workflowChangeListeners.add(listener);
  return () => workflowChangeListeners.delete(listener);
}

export class ApplicationClientError extends Error {
  constructor(message, { status = 0, code = "ui.client_error", requestId = null, cause = null } = {}) {
    super(message, cause === null ? undefined : { cause });
    this.name = "ApplicationClientError";
    this.status = status;
    this.code = code;
    this.requestId = requestId;
  }
}

function requestId(prefix) {
  if (typeof globalThis.crypto?.randomUUID === "function") {
    return `${prefix}-${globalThis.crypto.randomUUID()}`;
  }
  const bytes = new Uint8Array(16);
  globalThis.crypto.getRandomValues(bytes);
  return `${prefix}-${Array.from(bytes, (value) => value.toString(16).padStart(2, "0")).join("")}`;
}

// Source335a X3: the browser's own zone name, so the times AR writes for the person are on the person's clock.
function pageTimeZone() {
  try {
    const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
    return typeof zone === "string" && /^[\x21-\x7e]{1,64}$/.test(zone) ? { [TIME_ZONE_HEADER]: zone } : {};
  } catch { return {}; }
}

function normalizePath(path) {
  if (
    typeof path !== "string" ||
    path.length < 2 ||
    path.length > 4096 ||
    !path.startsWith("/")
  ) {
    throw new TypeError("Application-service path is invalid");
  }
  if (
    new TextEncoder().encode(path).byteLength > 4096 ||
    path.startsWith("//") ||
    path.includes("\\") ||
    path.includes("#") ||
    /[\u0000-\u001F]/.test(path) ||
    path.split("?", 1)[0].split("/").includes("..")
  ) {
    throw new TypeError("Application-service path is invalid");
  }
  return path;
}

function normalizeTimeout(timeoutMs, maximum = MAX_TIMEOUT_MS) {
  if (!Number.isSafeInteger(timeoutMs) || timeoutMs < 1 || timeoutMs > maximum) {
    throw new RangeError(`timeoutMs must be within [1, ${maximum}]`);
  }
  return timeoutMs;
}

function encodeBody(method, body) {
  if (body === undefined) return null;
  if (method === "GET") throw new TypeError("GET application-service calls cannot contain a body");
  const encoded = JSON.stringify(body);
  if (encoded === undefined) throw new TypeError("Application-service body is not JSON serializable");
  if (new TextEncoder().encode(encoded).byteLength > MAX_JSON_REQUEST_BYTES) {
    throw new RangeError("Application-service body exceeds the browser-client limit");
  }
  return encoded;
}

async function readBoundedJson(response) {
  const rawLength = response.headers.get("Content-Length");
  if (rawLength === null || !/^\d+$/.test(rawLength)) {
    throw new ApplicationClientError("Application-service response has no bounded length", {
      status: response.status,
      code: "ui.response_length_invalid"
    });
  }
  const declaredLength = Number(rawLength);
  if (!Number.isSafeInteger(declaredLength) || declaredLength > MAX_JSON_RESPONSE_BYTES) {
    throw new ApplicationClientError("Application-service response exceeds the browser-client limit", {
      status: response.status,
      code: "ui.response_too_large"
    });
  }
  const bytes = await response.arrayBuffer();
  if (bytes.byteLength !== declaredLength || bytes.byteLength > MAX_JSON_RESPONSE_BYTES) {
    throw new ApplicationClientError("Application-service response length is inconsistent", {
      status: response.status,
      code: "ui.response_length_mismatch"
    });
  }
  try {
    return JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(bytes));
  } catch (cause) {
    throw new ApplicationClientError("Application-service response is not valid JSON", {
      status: response.status,
      code: "ui.response_invalid",
      cause
    });
  }
}

function responseError(response, payload, fallbackRequestId, status = response.status) {
  const error = payload && typeof payload === "object" ? payload.error : null;
  const message = typeof error?.message === "string" && error.message
    ? error.message
    : `Application-service request failed with ${status}`;
  const code = typeof error?.code === "string" && error.code
    ? error.code
    : "ui.request_failed";
  const responseRequestId = response.headers.get(REQUEST_ID_HEADER);
  return new ApplicationClientError(message, {
    status,
    code,
    requestId: responseRequestId || fallbackRequestId
  });
}

// CLI16: a 401, or a 403 whose envelope says the CSRF token is stale, means the in-memory
// session no longer matches the server. Every other 403 is an ordinary authorization denial.
function isStaleSessionAuth(status, payload) {
  if (status === 401) return true;
  return status === 403 && Boolean(
    payload &&
    typeof payload === "object" &&
    payload.error &&
    typeof payload.error === "object" &&
    payload.error.code === "ui.csrf_required"
  );
}

function boundedStreamLimit(value, name, maximum) {
  if (!Number.isSafeInteger(value) || value < 1 || value > maximum) {
    throw new RangeError(`${name} must be within [1, ${maximum}]`);
  }
  return value;
}

class IncrementalEventStreamParser {
  constructor({ maxEventBytes, maxEvents, onEvent }) {
    this._maxEventBytes = maxEventBytes;
    this._maxEvents = maxEvents;
    this._onEvent = onEvent;
    this._lineBuffer = new Uint8Array(Math.min(4096, maxEventBytes));
    this._lineBytes = 0;
    this._recordBytes = 0;
    this._skipLf = false;
    this._recordBoundaryPending = false;
    this._eventType = "message";
    this._eventId = "";
    this._dataLines = [];
    this._eventCount = 0;
    this._lastSequence = 0;
    this._terminal = null;
  }

  push(chunk) {
    if (chunk.byteLength === 0) return;
    let start = 0;
    if (this._skipLf) {
      this._skipLf = false;
      if (chunk[0] === 0x0A) {
        this._appendFramingBytes(1);
        start = 1;
      }
      this._completePendingRecordBoundary();
    }
    for (let index = start; index < chunk.length; index += 1) {
      const byte = chunk[index];
      if (byte !== 0x0A && byte !== 0x0D) continue;
      this._appendLineBytes(chunk.subarray(start, index));
      this._appendFramingBytes(1);
      this._finishLine({ deferRecordBoundary: byte === 0x0D });
      if (byte === 0x0D) this._skipLf = true;
      start = index + 1;
      if (this._skipLf && start < chunk.length) {
        this._skipLf = false;
        if (chunk[start] === 0x0A) {
          this._appendFramingBytes(1);
          start += 1;
        }
        this._completePendingRecordBoundary();
        index = start - 1;
      }
    }
    this._appendLineBytes(chunk.subarray(start));
  }

  finish() {
    if (this._lineBytes > 0) this._finishLine();
    this._dispatch();
    if (this._terminal === null) {
      throw new ApplicationClientError(
        "Application-service stream ended without a terminal event",
        { code: "ui.stream_incomplete" }
      );
    }
    return { eventCount: this._eventCount, terminal: this._terminal };
  }

  _appendLineBytes(bytes) {
    if (bytes.byteLength === 0) return;
    const required = this._lineBytes + bytes.byteLength;
    this._recordBytes += bytes.byteLength;
    if (this._recordBytes > this._maxEventBytes) {
      throw new ApplicationClientError(
        "Application-service stream event exceeds the browser-client limit",
        { code: "ui.stream_event_too_large" }
      );
    }
    if (required > this._lineBuffer.byteLength) {
      let capacity = this._lineBuffer.byteLength;
      while (capacity < required) {
        capacity = Math.min(this._maxEventBytes, Math.max(capacity * 2, required));
      }
      const replacement = new Uint8Array(capacity);
      replacement.set(this._lineBuffer.subarray(0, this._lineBytes));
      this._lineBuffer = replacement;
    }
    this._lineBuffer.set(bytes, this._lineBytes);
    this._lineBytes = required;
  }

  _appendFramingBytes(count) {
    this._recordBytes += count;
    if (this._recordBytes > this._maxEventBytes) {
      throw new ApplicationClientError(
        "Application-service stream event exceeds the browser-client limit",
        { code: "ui.stream_event_too_large" }
      );
    }
  }

  _completePendingRecordBoundary() {
    if (!this._recordBoundaryPending) return;
    this._recordBoundaryPending = false;
    this._recordBytes = 0;
  }

  _finishLine({ deferRecordBoundary = false } = {}) {
    const bytes = this._lineBuffer.subarray(0, this._lineBytes);
    this._lineBytes = 0;
    let line;
    try {
      line = new TextDecoder("utf-8", { fatal: true }).decode(bytes);
    } catch (cause) {
      throw new ApplicationClientError("Application-service stream is not valid UTF-8", {
        code: "ui.stream_invalid",
        cause
      });
    }
    if (line === "") {
      this._dispatch();
      if (deferRecordBoundary) this._recordBoundaryPending = true;
      else this._recordBytes = 0;
      return;
    }
    if (line.startsWith(":")) return;
    const separator = line.indexOf(":");
    const field = separator === -1 ? line : line.slice(0, separator);
    let value = separator === -1 ? "" : line.slice(separator + 1);
    if (value.startsWith(" ")) value = value.slice(1);
    if (field === "event") this._eventType = value;
    else if (field === "id") {
      if (value.includes("\u0000")) {
        throw new ApplicationClientError("Application-service stream id is invalid", {
          code: "ui.stream_invalid"
        });
      }
      this._eventId = value;
    } else if (field === "data") {
      this._dataLines.push(value);
    }
  }

  _dispatch() {
    if (this._dataLines.length === 0) {
      this._resetRecord();
      return;
    }
    if (this._terminal !== null) {
      throw new ApplicationClientError(
        "Application-service stream contains data after its terminal event",
        { code: "ui.stream_invalid" }
      );
    }
    this._eventCount += 1;
    if (this._eventCount > this._maxEvents) {
      throw new ApplicationClientError("Application-service stream exceeds its event limit", {
        code: "ui.stream_event_limit"
      });
    }
    let payload;
    try {
      payload = JSON.parse(this._dataLines.join("\n"));
    } catch (cause) {
      throw new ApplicationClientError("Application-service stream contains invalid JSON", {
        code: "ui.stream_invalid",
        cause
      });
    }
    if (this._eventType === "response.completed" || this._eventType === "response.failed") {
      if (this._eventId !== "") {
        throw new ApplicationClientError("Application-service terminal stream id is invalid", {
          code: "ui.stream_invalid"
        });
      }
      this._terminal = { eventType: this._eventType, payload };
    } else {
      if (
        !payload ||
        typeof payload !== "object" ||
        Array.isArray(payload) ||
        !Number.isSafeInteger(payload.sequence) ||
        payload.sequence !== this._lastSequence + 1 ||
        payload.event_type !== this._eventType ||
        typeof payload.data !== "object" ||
        payload.data === null ||
        Array.isArray(payload.data) ||
        (this._eventId && this._eventId !== String(payload.sequence))
      ) {
        throw new ApplicationClientError("Application-service stream event is invalid", {
          code: "ui.stream_invalid"
        });
      }
      this._lastSequence = payload.sequence;
      this._onEvent(Object.freeze({
        sequence: payload.sequence,
        eventType: payload.event_type,
        data: payload.data
      }));
    }
    this._resetRecord();
  }

  _resetRecord() {
    this._eventType = "message";
    this._eventId = "";
    this._dataLines = [];
  }
}

async function readBoundedEventStream(
  response,
  {
    maxResponseBytes = MAX_JSON_RESPONSE_BYTES,
    maxEventBytes = Math.min(MAX_STREAM_EVENT_BYTES, maxResponseBytes),
    maxEvents = MAX_STREAM_EVENTS,
    onEvent = () => {}
  } = {}
) {
  boundedStreamLimit(maxResponseBytes, "maxResponseBytes", MAX_JSON_RESPONSE_BYTES);
  boundedStreamLimit(
    maxEventBytes,
    "maxEventBytes",
    Math.min(MAX_STREAM_EVENT_BYTES, maxResponseBytes)
  );
  boundedStreamLimit(maxEvents, "maxEvents", MAX_STREAM_EVENTS);
  if (typeof onEvent !== "function") throw new TypeError("onEvent must be a function");
  const contentType = response.headers.get("Content-Type")?.split(";", 1)[0].trim().toLowerCase();
  if (contentType !== "text/event-stream" || response.body === null) {
    throw new ApplicationClientError("Application-service response is not an event stream", {
      status: response.status,
      code: "ui.stream_response_invalid"
    });
  }
  const reader = response.body.getReader();
  const parser = new IncrementalEventStreamParser({
    maxEventBytes,
    maxEvents,
    onEvent
  });
  let receivedBytes = 0;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      if (!(value instanceof Uint8Array)) {
        throw new ApplicationClientError("Application-service stream yielded invalid bytes", {
          status: response.status,
          code: "ui.stream_response_invalid"
        });
      }
      receivedBytes += value.byteLength;
      if (receivedBytes > maxResponseBytes) {
        throw new ApplicationClientError("Application-service stream exceeds the browser-client limit", {
          status: response.status,
          code: "ui.response_too_large"
        });
      }
      parser.push(value);
    }
    return parser.finish();
  } catch (cause) {
    try {
      await reader.cancel(cause);
    } catch (_ignored) {
      // The original bounded-read error remains authoritative.
    }
    if (cause instanceof ApplicationClientError) throw cause;
    throw new ApplicationClientError("Application-service stream could not be read", {
      status: response.status,
      code: "ui.stream_response_invalid",
      cause
    });
  } finally {
    reader.releaseLock();
  }
}

function validateSession(payload) {
  if (
    !payload ||
    typeof payload !== "object" ||
    payload.schema_version !== 1 ||
    typeof payload.session_id !== "string" ||
    !/^ui-[a-f0-9]{32}$/.test(payload.session_id) ||
    typeof payload.csrf_token !== "string" ||
    !/^[A-Za-z0-9_-]{43}$/.test(payload.csrf_token) ||
    payload.api_prefix !== API_PREFIX ||
    !Number.isSafeInteger(payload.expires_at_ms) ||
    !Number.isSafeInteger(payload.idle_timeout_seconds)
  ) {
    throw new ApplicationClientError("First-party UI session response is invalid", {
      code: "ui.session_response_invalid"
    });
  }
  return Object.freeze({
    sessionId: payload.session_id,
    csrfToken: payload.csrf_token,
    expiresAtMs: payload.expires_at_ms,
    idleTimeoutSeconds: payload.idle_timeout_seconds
  });
}

function readCancellationError(signal) {
  const reason = signal?.reason;
  if (reason && typeof reason === "object" && typeof reason.name === "string") {
    return reason;
  }
  const error = new Error("Browser read request was cancelled");
  error.name = "AbortError";
  return error;
}

class ReadRequestCoordinator {
  constructor() {
    this._active = new Set();
    this._activeKeys = new Set();
    this._queue = [];
    this._disposed = false;
    this._reads = new Map();
    this._owners = new Set();
  }

  run(key, operation, ownerSignal = null) {
    if (typeof key !== "string" || key.length < 1) throw new TypeError("read key must be a string");
    if (typeof operation !== "function") throw new TypeError("read operation must be a function");
    if (this._disposed) {
      return Promise.reject(new ApplicationClientError(
        "Browser read coordinator is disposed",
        { code: "ui.client_disposed" }
      ));
    }
    if (ownerSignal?.aborted) return Promise.reject(readCancellationError(ownerSignal));
    if ((!this._reads.has(key) && this._queue.length >= MAX_QUEUED_READ_REQUESTS) ||
        this._owners.size >= MAX_QUEUED_READ_REQUESTS * 2) {
      return Promise.reject(new ApplicationClientError(
        "Browser read request queue is full",
        { status: 429, code: "ui.client_read_queue_limit" }
      ));
    }

    return new Promise((resolve, reject) => {
      let entry = this._reads.get(key);
      if (!entry) {
        entry = { key, operation, transportController: null, state: "queued", owners: new Set() };
        this._reads.set(key, entry);
        this._queue.push(entry);
      }
      const owner = { entry, ownerSignal, resolve, reject, settled: false, onAbort: null };
      owner.onAbort = () => this._cancelOwner(owner);
      ownerSignal?.addEventListener("abort", owner.onAbort, { once: true });
      entry.owners.add(owner);
      this._owners.add(owner);
      this._drain();
    });
  }

  dispose() {
    if (this._disposed) return false;
    this._disposed = true;
    const error = new ApplicationClientError(
      "Browser read coordinator is disposed",
      { code: "ui.client_disposed" }
    );
    for (const entry of this._queue.splice(0)) {
      entry.state = "cancelled";
      for (const owner of entry.owners) this._rejectOwner(owner, error);
    }
    for (const entry of this._active) {
      for (const owner of entry.owners) this._rejectOwner(owner, error);
      entry.transportController.abort();
    }
    this._reads.clear();
    return true;
  }

  _cancelOwner(owner) {
    if (owner.settled) return;
    const entry = owner.entry;
    this._rejectOwner(owner, readCancellationError(owner.ownerSignal));
    if (entry.state === "queued" && entry.owners.size === 0) {
      const index = this._queue.indexOf(entry);
      if (index !== -1) this._queue.splice(index, 1);
      entry.state = "cancelled";
      this._reads.delete(entry.key);
    }
    // A detached view releases its subscription. The transport still occupies
    // a bounded slot until it settles, because abort is not a server cleanup ack.
  }

  _resolveOwner(entry, value) {
    if (entry.settled) return;
    entry.settled = true;
    this._removeOwnerListener(entry);
    entry.resolve(value);
  }

  _rejectOwner(entry, error) {
    if (entry.settled) return;
    entry.settled = true;
    this._removeOwnerListener(entry);
    entry.reject(error);
  }

  _removeOwnerListener(entry) {
    entry.ownerSignal?.removeEventListener("abort", entry.onAbort);
    entry.entry.owners.delete(entry);
    this._owners.delete(entry);
  }

  _drain() {
    while (!this._disposed && this._active.size < MAX_ACTIVE_READ_REQUESTS && this._queue.length > 0) {
      const index = this._queue.findIndex(
        (candidate) => candidate.state === "queued" &&
          candidate.owners.size > 0 && !this._activeKeys.has(candidate.key)
      );
      if (index === -1) return;
      const [entry] = this._queue.splice(index, 1);
      entry.state = "active";
      entry.transportController = new AbortController();
      this._active.add(entry);
      this._activeKeys.add(entry.key);
      Promise.resolve()
        .then(() => entry.operation(entry.transportController.signal))
        .then((value) => {
          this._reads.delete(entry.key);
          const owners = [...entry.owners];
          owners.forEach((owner, index) => this._resolveOwner(owner,
            index === owners.length - 1 ? value : structuredClone(value)));
        })
        .catch((error) => {
          if (this._reads.get(entry.key) === entry) this._reads.delete(entry.key);
          for (const owner of entry.owners) this._rejectOwner(owner, error);
        })
        .finally(() => {
          entry.state = "complete";
          this._active.delete(entry);
          this._activeKeys.delete(entry.key);
          if (this._reads.get(entry.key) === entry) this._reads.delete(entry.key);
          this._drain();
        });
    }
  }
}

// Page-shared first-party transports leave a bounded control lane. Unrelated
// media and other tabs do not use this scheduler; no universal socket guarantee.
const transportLane = { active: 0, queue: [] };
const controlLane = { active: 0, queue: [] };
function takeTransport(signal, control) {
  const lane = control ? controlLane : transportLane;
  const limit = control ? 1 : 5;
  return new Promise((resolve, reject) => {
    let queued = false;
    let settled = false;
    const abort = () => {
      if (settled) return;
      settled = true;
      if (queued) lane.queue.splice(lane.queue.indexOf(start), 1);
      signal.removeEventListener("abort", abort);
      reject(readCancellationError(signal));
    };
    const start = () => {
      if (settled) return;
      settled = true;
      signal.removeEventListener("abort", abort);
      lane.active += 1;
      let released = false;
      resolve(() => {
        if (released) return;
        released = true;
        lane.active -= 1;
        while (lane.active < limit && lane.queue.length) lane.queue.shift()();
      });
    };
    if (signal.aborted) return abort();
    signal.addEventListener("abort", abort, { once: true });
    if (lane.active < limit) return start();
    if (lane.queue.length >= (control ? 1 : 64)) {
      settled = true;
      signal.removeEventListener("abort", abort);
      return reject(new ApplicationClientError("Browser transport queue is full", {
        status: 429, code: "ui.client_concurrency_limit"
      }));
    }
    queued = true;
    lane.queue.push(start);
  });
}

export class FirstPartyApplicationClient {
  constructor({
    fetchImpl = globalThis.fetch?.bind(globalThis),
    setTimeoutImpl = globalThis.setTimeout?.bind(globalThis),
    clearTimeoutImpl = globalThis.clearTimeout?.bind(globalThis)
  } = {}) {
    if (typeof fetchImpl !== "function") throw new TypeError("fetchImpl must be a function");
    if (typeof setTimeoutImpl !== "function") throw new TypeError("setTimeoutImpl must be a function");
    if (typeof clearTimeoutImpl !== "function") throw new TypeError("clearTimeoutImpl must be a function");
    this._fetch = fetchImpl;
    this._setTimeout = setTimeoutImpl;
    this._clearTimeout = clearTimeoutImpl;
    this._session = null;
    this._hostPlatform = "windows";
    this._sessionPromise = null;
    this._activeControllers = new Set();
    this._controlControllers = new Set();
    this._readCoordinator = new ReadRequestCoordinator();
    this._readGeneration = 0;
    this._disposed = false;
    const loadedRevision = globalThis.document?.querySelector?.('meta[name="agent-rocko-ui-revision"]')?.content;
    this._loadedUiRevision = typeof loadedRevision === "string" && UI_REVISION.test(loadedRevision)
      ? loadedRevision.toLowerCase()
      : null;
    this._uiOutdated = false;
    this._uiOutdatedListeners = new Set();
  }

  get disposed() {
    return this._disposed;
  }

  // Once the server reports a different revision from the loaded page, the tab needs a reload.
  get uiOutdated() {
    return this._uiOutdated;
  }

  isUiOutdated() {
    return this._uiOutdated;
  }

  // Calls `listener` once when the page becomes outdated (at once when it already is). Returns an unsubscribe function.
  onUiOutdated(listener) {
    if (typeof listener !== "function") throw new TypeError("listener must be a function");
    if (this._uiOutdated) {
      listener();
      return () => {};
    }
    this._uiOutdatedListeners.add(listener);
    return () => { this._uiOutdatedListeners.delete(listener); };
  }

  _observeUiRevision(revision) {
    if (typeof revision !== "string" || !UI_REVISION.test(revision)) return;
    revision = revision.toLowerCase();
    if (this._loadedUiRevision === null) {
      this._loadedUiRevision = revision;
      return;
    }
    if (this._uiOutdated || revision === this._loadedUiRevision) return;
    this._uiOutdated = true;
    const listeners = [...this._uiOutdatedListeners];
    this._uiOutdatedListeners.clear();
    for (const listener of listeners) {
      try { listener(); } catch (error) { queueMicrotask(() => { throw error; }); }
    }
  }

  // Linux portable: the host the server runs on, from the UI session ("linux" or "windows", the default until a
  // session says otherwise). Windows-only controls hide themselves when it is "linux".
  hostPlatform() {
    return this._hostPlatform;
  }

  async readHostPlatform() {
    await this._ensureSession();
    return this.hostPlatform();
  }

  abortActive() {
    for (const controller of [...this._activeControllers, ...this._controlControllers]) controller.abort();
  }

  resetSession(expectedSession = null) {
    if (expectedSession === null || this._session === expectedSession) this._session = null;
  }

  dispose() {
    if (this._disposed) return false;
    this._disposed = true;
    this.resetSession();
    this._readCoordinator.dispose();
    this.abortActive();
    return true;
  }

  _assertUsable() {
    if (this._disposed) {
      throw new ApplicationClientError("Browser application-service client is disposed", {
        code: "ui.client_disposed"
      });
    }
  }

  async _fetchResponse(path, init, timeoutMs, externalSignal, consume, {
    control = false, onDispatch = null, currentUiRequired = false
  } = {}) {
    this._assertUsable();
    if (typeof consume !== "function") throw new TypeError("consume must be a function");
    const controllers = control ? this._controlControllers : this._activeControllers;
    if (controllers.size >= (control ? 1 : MAX_ACTIVE_REQUESTS)) {
      throw new ApplicationClientError("Browser application-service concurrency limit reached", {
        status: 429,
        code: "ui.client_concurrency_limit"
      });
    }
    const controller = new AbortController();
    const abortFromExternal = () => controller.abort();
    if (externalSignal?.aborted) controller.abort();
    else externalSignal?.addEventListener("abort", abortFromExternal, { once: true });
    controllers.add(controller);
    const dispatchDeadline = performance.now() + timeoutMs;
    let timerExpired = false;
    const timer = this._setTimeout(() => {
      timerExpired = true;
      controller.abort();
    }, timeoutMs);
    let releaseTransport = null;
    try {
      releaseTransport = await takeTransport(controller.signal, control);
      this._assertUsable();
      if (controller.signal.aborted) throw readCancellationError(controller.signal);
      if (currentUiRequired && this.isUiOutdated()) {
        throw new ApplicationClientError(UI_OUTDATED_SEND_ERROR, { code: "ui.outdated" });
      }
      const remaining = Math.floor(dispatchDeadline - performance.now());
      if (remaining <= 0) { timerExpired = true; throw new Error("Dispatch deadline expired"); }
      if (init.headers && Object.hasOwn(init.headers, TIMEOUT_HEADER)) {
        init = { ...init, headers: { ...init.headers, [TIMEOUT_HEADER]: String(remaining) } };
      }
      if (onDispatch) onDispatch();
      if (controller.signal.aborted) throw readCancellationError(controller.signal);
      const response = await this._fetch(path, {
        ...init,
        cache: "no-store",
        credentials: "same-origin",
        mode: "same-origin",
        redirect: "error",
        referrerPolicy: "no-referrer",
        signal: controller.signal
      });
      const sourceRevision = response.headers.get("X-Agent-Rocko-Source-Revision");
      if (/^[0-9a-f]{64}$/.test(sourceRevision ?? "")) this.diagnosticSourceRevision = sourceRevision;
      this._observeUiRevision(response.headers.get(UI_REVISION_HEADER));
      const startupNotice = response.headers.get("X-Agent-Rocko-Startup-Notice");
      if (typeof startupNotice === "string" && startupNotice.length <= 1024 && /^[\x20-\x7e]+$/.test(startupNotice)) this.startupNotice = startupNotice;
      return await consume(response);
    } catch (error) {
      if (timerExpired && !externalSignal?.aborted && !this._disposed) {
        throw new ApplicationClientError("The request timed out. Review saved activity before retrying.", {
          code: "ui.request_timeout", requestId: init.headers?.[REQUEST_ID_HEADER] ?? null });
      }
      if (error instanceof Error && Object.isExtensible(error) && !error.requestId)
        error.requestId = init.headers?.[REQUEST_ID_HEADER] ?? null;
      throw error;
    } finally {
      this._clearTimeout(timer);
      externalSignal?.removeEventListener("abort", abortFromExternal);
      controllers.delete(controller);
      releaseTransport?.();
    }
  }

  async _fetchJson(path, init, timeoutMs, externalSignal = null, options = {}) {
    return this._fetchResponse(
      path,
      init,
      timeoutMs,
      externalSignal,
      async (response) => ({ response, payload: await readBoundedJson(response) }),
      options
    );
  }

  async _openSession() {
    this._assertUsable();
    const id = requestId("ui-session");
    const { response, payload } = await this._fetchJson(
      SESSION_PATH,
      {
        method: "GET",
        headers: {
          Accept: "application/json",
          [UI_MARKER_HEADER]: "1",
          [REQUEST_ID_HEADER]: id,
          [TIMEOUT_HEADER]: String(SESSION_TIMEOUT_MS),
          ...pageTimeZone()
        }
      },
      SESSION_TIMEOUT_MS
    );
    if (!response.ok) throw responseError(response, payload, id);
    this._assertUsable();
    this._session = validateSession(payload);
    const platform = response.headers.get("X-Agent-Rocko-Host-Platform") ?? payload.host_platform;
    this._hostPlatform = platform === "linux" ? "linux" : "windows";
    return this._session;
  }

  async _ensureSession() {
    this._assertUsable();
    if (this._session !== null) return this._session;
    if (this._sessionPromise === null) {
      this._sessionPromise = this._openSession().finally(() => {
        this._sessionPromise = null;
      });
    }
    return this._sessionPromise;
  }

  async cancelRequest({ requestId: target, sessionId, signal = null } = {}) {
    this._assertUsable();
    if (typeof target !== "string" || !/^[A-Za-z0-9][A-Za-z0-9._:-]{0,255}$/.test(target)) {
      throw new TypeError("Use the request ID to cancel the correct job.");
    }
    const session = this._session;
    if (!session || session.sessionId !== sessionId) {
      throw new ApplicationClientError("The original browser session is unavailable; operation outcome is unknown", {
        code: "ui.cancel_session_changed"
      });
    }
    const id = requestId("ui-cancel");
    const { response, payload } = await this._fetchJson(`${SESSION_PATH}/cancel`, {
      method: "POST",
      headers: { Accept: "application/json", "Content-Type": "application/json",
        [UI_MARKER_HEADER]: "1", [REQUEST_ID_HEADER]: id, [CSRF_HEADER]: session.csrfToken },
      body: JSON.stringify({ request_id: target })
    }, 5000, signal, { control: true });
    if (isStaleSessionAuth(response.status, payload)) this.resetSession(session);
    if (!response.ok) throw responseError(response, payload, id);
    const result = payload?.result;
    if (payload?.ok !== true || !result || Object.keys(result).sort().join(",") !== "request_id,state" ||
        result.request_id !== target || !["signalled", "not_active"].includes(result.state)) {
      throw new ApplicationClientError("Cancellation acknowledgment is invalid", { code: "ui.cancel_response_invalid" });
    }
    return result;
  }

  async invoke(path, {
    method = "GET",
    body = undefined,
    timeoutMs = DEFAULT_TIMEOUT_MS,
    signal = null,
    readOnly = false,
    onRequest = null,
    poll = false
  } = {}) {
    this._assertUsable();
    const normalizedPath = normalizePath(path);
    const normalizedMethod = String(method).toUpperCase();
    if (!ALLOWED_METHODS.has(normalizedMethod)) throw new TypeError("Application-service method is invalid");
    if (typeof readOnly !== "boolean") throw new TypeError("Application-service readOnly must be a boolean");
    if (typeof poll !== "boolean") throw new TypeError("Application-service poll must be a boolean");
    const pollMarked = poll && normalizedMethod === "GET";
    if (readOnly && !["GET", "POST"].includes(normalizedMethod)) {
      throw new TypeError("Application-service readOnly is valid only for GET or POST");
    }
    const coordinatedRead = normalizedMethod === "GET" || readOnly;
    if (onRequest !== null && (typeof onRequest !== "function" || coordinatedRead)) {
      throw new TypeError("Request identity callbacks require an unshared mutation");
    }
    const componentDownload = normalizedMethod === "POST" && normalizedPath === "/components/actions" &&
      body?.action === "pack_acquire";
    const modelLoad = normalizedMethod === "POST" && normalizedPath === "/models/fleet" &&
      ["load", "load_plan"].includes(body?.action);
    const selectedTimeout = normalizeTimeout(timeoutMs, componentDownload ? COMPONENT_DOWNLOAD_TIMEOUT_MS :
      modelLoad ? MODEL_LOAD_TIMEOUT_MS : MAX_TIMEOUT_MS);
    const encodedBody = encodeBody(normalizedMethod, body);
    const currentUiRequired = requiresCurrentUi(normalizedPath, normalizedMethod, body);
    const RETRY_DELAYS = [150, 300, 600];

    const invokeWithRetries = async (outerSignal) => {
      let attempts = 0;
      let authRetries = 0;
      const deadline = performance.now() + selectedTimeout;

      const remainingMs = () => Math.floor(deadline - performance.now());

      const backoff = (ms, signal) => new Promise((resolve, reject) => {
        if (ms <= 0) return resolve();
        let timer = null;
        const cleanup = () => {
          if (timer !== null) {
            this._clearTimeout(timer);
            timer = null;
          }
          if (signal) signal.removeEventListener("abort", onAbort);
        };
        const onAbort = () => {
          cleanup();
          reject(readCancellationError(signal));
        };
        if (signal) signal.addEventListener("abort", onAbort);
        if (signal?.aborted) {
          cleanup();
          return reject(readCancellationError(signal));
        }
        timer = this._setTimeout(() => {
          cleanup();
          resolve();
        }, ms);
      });

      while (true) {
        if (outerSignal?.aborted) throw readCancellationError(outerSignal);
        const timeLeft = remainingMs();
        if (timeLeft <= 0) throw new ApplicationClientError("Application-service request timed out", { code: "ui.request_timeout" });

        const session = await this._ensureSession();
        if (outerSignal?.aborted) throw readCancellationError(outerSignal);

        const afterSessionTime = remainingMs();
        if (afterSessionTime <= 0) throw new ApplicationClientError("Application-service request timed out", { code: "ui.request_timeout" });

        const id = requestId("ui-request");
        const headers = {
          Accept: "application/json",
          [UI_MARKER_HEADER]: "1",
          [REQUEST_ID_HEADER]: id,
          [CSRF_HEADER]: session.csrfToken,
          [TIMEOUT_HEADER]: String(afterSessionTime)
        };
        if (encodedBody !== null) headers["Content-Type"] = "application/json";
        if (pollMarked) headers[POLL_HEADER] = "1";

        const { response, payload } = await this._fetchJson(
          `${API_PREFIX}${normalizedPath}`,
          { method: normalizedMethod, headers, body: encodedBody },
          afterSessionTime,
          outerSignal,
          { currentUiRequired, onDispatch: onRequest ? () => onRequest({ requestId: id, sessionId: session.sessionId }) : null }
        );

        if (isStaleSessionAuth(response.status, payload)) {
          this.resetSession(session);
          if (coordinatedRead && authRetries === 0 && !outerSignal?.aborted) {
            authRetries += 1;
            continue;
          }
        }

        if (
          coordinatedRead &&
          response.status === 429 &&
          payload &&
          typeof payload === "object" &&
          payload.error &&
          payload.error.code === "ui.concurrent_limit" &&
          attempts < RETRY_DELAYS.length &&
          !outerSignal?.aborted
        ) {
          const delay = Math.min(RETRY_DELAYS[attempts], remainingMs());
          if (delay > 0) {
            await backoff(delay, outerSignal);
          }
          attempts += 1;
          continue;
        }

        if (!response.ok) throw responseError(response, payload, id);

        if (!payload || typeof payload !== "object" || payload.ok !== true || !("result" in payload)) {
          throw new ApplicationClientError("Application-service success envelope is invalid", {
            status: response.status,
            code: "ui.response_envelope_invalid",
            requestId: id
          });
        }
        if (normalizedMethod === "POST" && normalizedPath === "/orchestrators/actions") {
          const submitted = JSON.parse(encodedBody ?? "null");
          if (typeof submitted?.workflow_id === "string") {
            for (const listener of [...workflowChangeListeners]) {
              // A view failure must not turn an acknowledged mutation into a retry.
              try {
                Promise.resolve(listener(submitted.workflow_id)).catch(() => {});
              } catch { /* view owns reconciliation */ }
            }
          }
        }
        return payload.result;
      }
    };

    if (coordinatedRead) {
      return this._readCoordinator.run(
        JSON.stringify([this._readGeneration, normalizedMethod, normalizedPath, encodedBody, selectedTimeout, pollMarked]),
        (transportSignal) => invokeWithRetries(transportSignal),
        signal
      );
    }
    this._readGeneration += 1;
    return invokeWithRetries(signal).finally(() => { this._readGeneration += 1; });
  }

  async stream(
    path,
    {
      method = "GET",
      body = undefined,
      timeoutMs = DEFAULT_TIMEOUT_MS,
      signal = null,
      maxResponseBytes = MAX_JSON_RESPONSE_BYTES,
      maxEventBytes = Math.min(MAX_STREAM_EVENT_BYTES, maxResponseBytes),
      maxEvents = MAX_STREAM_EVENTS,
      onEvent = () => {},
      poll = false
    } = {}
  ) {
    this._assertUsable();
    const normalizedPath = normalizePath(path);
    const normalizedMethod = String(method).toUpperCase();
    if (!ALLOWED_METHODS.has(normalizedMethod)) throw new TypeError("Application-service method is invalid");
    const chatTurn = normalizedMethod === "POST" && normalizedPath === "/orchestrators/chat" && body?.action === "send";
    const selectedTimeout = normalizeTimeout(timeoutMs, chatTurn ? CHAT_TURN_TIMEOUT_MS : MAX_TIMEOUT_MS);
    const encodedBody = encodeBody(normalizedMethod, body);
    const currentUiRequired = requiresCurrentUi(normalizedPath, normalizedMethod, body);
    boundedStreamLimit(maxResponseBytes, "maxResponseBytes", MAX_JSON_RESPONSE_BYTES);
    boundedStreamLimit(
      maxEventBytes,
      "maxEventBytes",
      Math.min(MAX_STREAM_EVENT_BYTES, maxResponseBytes)
    );
    boundedStreamLimit(maxEvents, "maxEvents", MAX_STREAM_EVENTS);
    if (typeof onEvent !== "function") throw new TypeError("onEvent must be a function");
    if (typeof poll !== "boolean") throw new TypeError("Application-service poll must be a boolean");

    const execute = async (retryCount) => {
      const session = await this._ensureSession();
      const id = requestId("ui-stream");
      const headers = {
        Accept: "text/event-stream",
        [UI_MARKER_HEADER]: "1",
        [REQUEST_ID_HEADER]: id,
        [CSRF_HEADER]: session.csrfToken,
        [TIMEOUT_HEADER]: String(selectedTimeout)
      };
      if (encodedBody !== null) headers["Content-Type"] = "application/json";
      if (poll && normalizedMethod === "GET") headers[POLL_HEADER] = "1";
      const result = await this._fetchResponse(
        `${API_PREFIX}${normalizedPath}`,
        { method: normalizedMethod, headers, body: encodedBody },
        selectedTimeout,
        signal,
        async (response) => {
          if (!response.ok) {
            return { response, errorPayload: await readBoundedJson(response) };
          }
          return {
            response,
            stream: await readBoundedEventStream(response, {
              maxResponseBytes,
              maxEventBytes,
              maxEvents,
              onEvent
            })
          };
        },
        { currentUiRequired }
      );
      if (isStaleSessionAuth(result.response.status, result.errorPayload)) {
        this.resetSession(session);
        if (normalizedMethod === "GET" && retryCount === 0 && !signal?.aborted) {
          return execute(1);
        }
      }
      if (!result.response.ok) {
        throw responseError(result.response, result.errorPayload, id);
      }
      const { terminal, eventCount } = result.stream;
      const payload = terminal.payload;
      if (
        !payload ||
        typeof payload !== "object" ||
        typeof payload.ok !== "boolean" ||
        !Number.isSafeInteger(payload.status)
      ) {
        throw new ApplicationClientError("Application-service stream terminal envelope is invalid", {
          status: result.response.status,
          code: "ui.response_envelope_invalid",
          requestId: id
        });
      }
      if (terminal.eventType === "response.failed" || payload.ok !== true || !("result" in payload)) {
        // HTTP 200 opened the stream; the terminal envelope carries the actual
        // application failure status (for example a policy rejection with 409).
        throw responseError(result.response, payload, id, payload.status);
      }
      return Object.freeze({ result: payload.result, eventCount });
    };

    if (normalizedMethod !== "GET") {
      this._readGeneration += 1;
      return execute(0).finally(() => { this._readGeneration += 1; });
    }
    return execute(0);
  }
}

export const APPLICATION_CLIENT_LIMITS = Object.freeze({
  maximumActiveRequests: MAX_ACTIVE_REQUESTS,
  maximumActiveReadRequests: MAX_ACTIVE_READ_REQUESTS,
  maximumQueuedReadRequests: MAX_QUEUED_READ_REQUESTS,
  maximumJsonRequestBytes: MAX_JSON_REQUEST_BYTES,
  maximumJsonResponseBytes: MAX_JSON_RESPONSE_BYTES,
  maximumStreamEventBytes: MAX_STREAM_EVENT_BYTES,
  maximumStreamEvents: MAX_STREAM_EVENTS
});
