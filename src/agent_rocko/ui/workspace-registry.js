"use strict";

import {
  OrchestratorClient,
  validateExternalIdentifier
} from "./orchestrator-client.js";
import { CanvasClient } from "./canvas-client.js";

export const MAX_WORKSPACE_HANDLES = 256;
export const MAX_HOT_WORKSPACES = 4;
export const MAX_WORKSPACE_RESOURCES = 64;
export const MAX_CANVAS_DIRECTORY_PAGES = 16;
export const CANVAS_DIRECTORY_PAGE_SIZE = 100;
export const CANVAS_EVENT_PAGE_SIZE = 100;

const MAX_LOCAL_ID_CHARACTERS = 96;
const LOCAL_ID = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,95}$/;
const TOKEN = /^[A-Za-z0-9_-]{43}$/;
const ORCHESTRATOR_KINDS = new Set(["master_orchestrator", "sub_orchestrator"]);
const CANVAS_LIFECYCLES = new Set(["active", "archived", "deleted"]);
const DEFAULT_CANVAS_NAME = "Primary workspace";

export class WorkspaceRegistryError extends Error {
  constructor(message, code = "workspace.invalid_state") {
    super(message);
    this.name = "WorkspaceRegistryError";
    this.code = code;
  }
}

export class WorkspaceCapacityError extends WorkspaceRegistryError {
  constructor(message) {
    super(message, "workspace.capacity_exceeded");
    this.name = "WorkspaceCapacityError";
  }
}

export class WorkspaceStaleResultError extends WorkspaceRegistryError {
  constructor() {
    super("workspace changed before an asynchronous result completed", "workspace.stale_result");
    this.name = "WorkspaceStaleResultError";
  }
}

function validateLocalIdentifier(value, field) {
  if (typeof value !== "string" || !LOCAL_ID.test(value)) {
    throw new TypeError(`${field} must be a bounded Canvas-local identifier`);
  }
  return value;
}

function optionalExternalIdentifier(value, field) {
  return value === null || value === undefined
    ? null
    : validateExternalIdentifier(value, field);
}

function requireObject(value, field) {
  if (value === null || typeof value !== "object" || Array.isArray(value)) {
    throw new WorkspaceRegistryError(`${field} must be an object`, "workspace.invalid_response");
  }
  return value;
}

function canonicalIdentity(identity) {
  const value = requireObject(identity, "workspace identity");
  const expected = ["capsuleId", "sessionId", "operationId", "projectId"];
  if (
    Object.keys(value).some((field) => !expected.includes(field)) ||
    expected.some((field) => !(field in value))
  ) {
    throw new TypeError("workspace identity fields are invalid");
  }
  return Object.freeze({
    capsuleId: validateExternalIdentifier(value.capsuleId, "capsule_id"),
    sessionId: validateExternalIdentifier(value.sessionId, "session_id"),
    operationId: optionalExternalIdentifier(value.operationId, "operation_id"),
    projectId: optionalExternalIdentifier(value.projectId, "project_id")
  });
}

export function canonicalWorkspaceKey(identity) {
  const normalized = canonicalIdentity(identity);
  return JSON.stringify([
    1,
    normalized.capsuleId,
    normalized.sessionId,
    normalized.operationId,
    normalized.projectId
  ]);
}

function exactScope(summary, identity) {
  return (
    summary.owner_capsule_id === identity.capsuleId &&
    summary.session_id === identity.sessionId &&
    summary.operation_id === identity.operationId &&
    summary.project_id === identity.projectId
  );
}

function validateSummary(summary) {
  const value = requireObject(summary, "Canvas directory summary");
  const expectedFields = [
    "canvas_id",
    "owner_capsule_id",
    "session_id",
    "operation_id",
    "project_id",
    "name",
    "lifecycle",
    "revision",
    "change_token",
    "updated_at_ns"
  ];
  if (
    Object.keys(value).length !== expectedFields.length ||
    expectedFields.some((field) => !Object.hasOwn(value, field))
  ) {
    throw new WorkspaceRegistryError(
      "Canvas directory summary fields are invalid",
      "workspace.invalid_response"
    );
  }
  validateLocalIdentifier(value.canvas_id, "canvas_id");
  validateExternalIdentifier(value.owner_capsule_id, "owner_capsule_id");
  validateExternalIdentifier(value.session_id, "session_id");
  optionalExternalIdentifier(value.operation_id, "operation_id");
  optionalExternalIdentifier(value.project_id, "project_id");
  if (
    typeof value.name !== "string" ||
    value.name.length === 0 ||
    new TextEncoder().encode(value.name).byteLength > 256
  ) {
    throw new WorkspaceRegistryError(
      "Canvas directory summary name is invalid",
      "workspace.invalid_response"
    );
  }
  if (!CANVAS_LIFECYCLES.has(value.lifecycle)) {
    throw new WorkspaceRegistryError(
      "Canvas directory summary lifecycle is invalid",
      "workspace.invalid_response"
    );
  }
  if (!Number.isSafeInteger(value.revision) || value.revision < 1) {
    throw new WorkspaceRegistryError(
      "Canvas directory summary revision is invalid",
      "workspace.invalid_response"
    );
  }
  if (typeof value.change_token !== "string" || !TOKEN.test(value.change_token)) {
    throw new WorkspaceRegistryError(
      "Canvas directory summary change token is invalid",
      "workspace.invalid_response"
    );
  }
  // Nanosecond timestamps currently cross JSON as numbers and can exceed the
  // browser's exact-integer range. They remain finite integer ordering hints;
  // revisions and all write preconditions stay safe integers.
  if (!Number.isInteger(value.updated_at_ns) || value.updated_at_ns < 1) {
    throw new WorkspaceRegistryError(
      "Canvas directory summary timestamp is invalid",
      "workspace.invalid_response"
    );
  }
  return value;
}

function assertSnapshotScope(snapshot, identity, expectedCanvasId) {
  if (snapshot.canvas_id !== expectedCanvasId) {
    throw new WorkspaceRegistryError("Canvas snapshot crossed identity", "workspace.invalid_response");
  }
  if (
    snapshot.owner_capsule_id !== identity.capsuleId ||
    snapshot.session_id !== identity.sessionId ||
    snapshot.operation_id !== identity.operationId ||
    snapshot.project_id !== identity.projectId
  ) {
    throw new WorkspaceRegistryError("Canvas snapshot crossed workspace scope", "workspace.invalid_response");
  }
  if (snapshot.lifecycle === "deleted") {
    throw new WorkspaceRegistryError(
      "selected Canvas is not readable as a live workspace",
      "workspace.canvas_unavailable"
    );
  }
  return snapshot;
}

function compareNewest(left, right) {
  if (left.updated_at_ns > right.updated_at_ns) return -1;
  if (left.updated_at_ns < right.updated_at_ns) return 1;
  return left.canvas_id < right.canvas_id ? -1 : left.canvas_id > right.canvas_id ? 1 : 0;
}

async function sha256Hex(value, cryptoProvider) {
  if (!cryptoProvider?.subtle || typeof cryptoProvider.subtle.digest !== "function") {
    throw new WorkspaceRegistryError(
      "WebCrypto SHA-256 is unavailable",
      "workspace.crypto_unavailable"
    );
  }
  const digest = await cryptoProvider.subtle.digest(
    "SHA-256",
    new TextEncoder().encode(value)
  );
  return Array.from(new Uint8Array(digest), (byte) =>
    byte.toString(16).padStart(2, "0")
  ).join("");
}

class WorkspaceHandle {
  constructor(identity, capsule, sequence) {
    this.identity = identity;
    this.key = canonicalWorkspaceKey(identity);
    this.capsule = capsule;
    this.canvasId = null;
    this.snapshot = null;
    this.state = "cold";
    this.active = false;
    this.hot = false;
    this.dirty = false;
    this.pinCount = 0;
    this.epoch = 0;
    this.lastUsed = sequence;
    this.disposed = false;
    this.readController = null;
    this.resources = new Set();
  }
}

export class WorkspaceRegistry {
  constructor({
    applicationClient = null,
    orchestratorClient = null,
    canvasClient = null,
    cryptoProvider = globalThis.crypto,
    maxHandles = MAX_WORKSPACE_HANDLES,
    maxHot = MAX_HOT_WORKSPACES
  }) {
    if (
      canvasClient === null &&
      (!applicationClient || typeof applicationClient.invoke !== "function")
    ) {
      throw new TypeError("applicationClient must expose invoke() when canvasClient is omitted");
    }
    if (!Number.isInteger(maxHandles) || maxHandles < 1 || maxHandles > MAX_WORKSPACE_HANDLES) {
      throw new RangeError(`maxHandles must be within [1, ${MAX_WORKSPACE_HANDLES}]`);
    }
    if (!Number.isInteger(maxHot) || maxHot < 1 || maxHot > MAX_HOT_WORKSPACES) {
      throw new RangeError(`maxHot must be within [1, ${MAX_HOT_WORKSPACES}]`);
    }
    this._orchestratorClient = orchestratorClient || new OrchestratorClient(applicationClient);
    if (typeof this._orchestratorClient.resolveCapsule !== "function") {
      throw new TypeError("orchestratorClient must expose resolveCapsule()");
    }
    this._ownsCanvasClient = canvasClient === null;
    this._canvasClient = canvasClient || new CanvasClient(applicationClient);
    for (const method of ["directory", "snapshot", "events", "create"]) {
      if (typeof this._canvasClient[method] !== "function") {
        throw new TypeError(`canvasClient must expose ${method}()`);
      }
    }
    this._crypto = cryptoProvider;
    this._maxHandles = maxHandles;
    this._maxHot = maxHot;
    this._handles = new Map();
    this._activeKey = null;
    this._sequence = 0;
    this._disposed = false;
    this._selectionEpoch = 0;
    this._activationController = null;
  }

  get size() {
    return this._handles.size;
  }

  get disposed() {
    return this._disposed;
  }

  get hotSize() {
    return Array.from(this._handles.values()).filter((handle) => handle.hot).length;
  }

  get activeHandle() {
    return this._activeKey === null ? null : this._handles.get(this._activeKey) || null;
  }

  handles() {
    return Object.freeze(Array.from(this._handles.values()));
  }

  _ensureLive() {
    if (this._disposed) {
      throw new WorkspaceRegistryError("workspace registry is disposed", "workspace.disposed");
    }
  }

  _touch(handle) {
    handle.lastUsed = ++this._sequence;
  }

  _resolveHandle(value) {
    const handle = typeof value === "string" ? this._handles.get(value) : value;
    if (!(handle instanceof WorkspaceHandle) || this._handles.get(handle.key) !== handle) {
      throw new WorkspaceRegistryError("workspace handle is not registered", "workspace.not_found");
    }
    return handle;
  }

  _assertEpoch(handle, epoch) {
    if (
      this._disposed ||
      handle.disposed ||
      handle.epoch !== epoch ||
      this._handles.get(handle.key) !== handle
    ) {
      throw new WorkspaceStaleResultError();
    }
  }

  _assertSelectionEpoch(epoch) {
    if (this._disposed || this._selectionEpoch !== epoch) {
      throw new WorkspaceStaleResultError();
    }
  }

  _cancelPendingActivation() {
    this._selectionEpoch += 1;
    this._activationController?.abort();
    this._activationController = null;
  }

  _cleanupResources(handle) {
    const errors = [];
    for (const dispose of Array.from(handle.resources)) {
      handle.resources.delete(dispose);
      try {
        dispose();
      } catch (error) {
        errors.push(error);
      }
    }
    if (errors.length) {
      throw new AggregateError(errors, "workspace resource disposal failed");
    }
  }

  _suspendHandle(handle) {
    handle.epoch += 1;
    handle.readController?.abort();
    handle.readController = null;
    handle.active = false;
    if (this._activeKey === handle.key) this._activeKey = null;
    if (!handle.disposed) handle.state = "suspended";
    this._cleanupResources(handle);
  }

  _evictHot(handle) {
    try {
      this._suspendHandle(handle);
    } finally {
      handle.hot = false;
      handle.snapshot = null;
      handle.state = "cold";
    }
  }

  _cleanEvictionCandidate({ hotOnly, exclude = null, allowActive = null }) {
    return Array.from(this._handles.values())
      .filter(
        (handle) =>
          handle !== exclude &&
          (!hotOnly || handle.hot) &&
          (!handle.active || handle === allowActive) &&
          !handle.dirty &&
          handle.pinCount === 0
      )
      .sort((left, right) => left.lastUsed - right.lastUsed || left.key.localeCompare(right.key))[0];
  }

  _makeHandleRoom() {
    if (this._handles.size < this._maxHandles) return;
    const candidate = this._cleanEvictionCandidate({ hotOnly: false });
    if (!candidate) {
      throw new WorkspaceCapacityError("all workspace handles are pinned or dirty");
    }
    this._disposeHandle(candidate, true);
  }

  _hotRoomCandidate(target, current) {
    if (target.hot || this.hotSize < this._maxHot) return null;
    const candidate = this._cleanEvictionCandidate({
      hotOnly: true,
      exclude: target,
      allowActive: current
    });
    if (!candidate) {
      throw new WorkspaceCapacityError("all hot workspaces are pinned or dirty");
    }
    return candidate;
  }

  async open(selection, { signal = null } = {}) {
    this._ensureLive();
    const request = requireObject(selection, "workspace selection");
    const allowedFields = ["capsuleId", "operationId", "projectId"];
    if (
      !Object.hasOwn(request, "capsuleId") ||
      Object.keys(request).some((field) => !allowedFields.includes(field))
    ) {
      throw new TypeError("workspace selection fields are invalid");
    }
    const capsuleId = validateExternalIdentifier(request.capsuleId, "capsule_id");
    const operationId = optionalExternalIdentifier(request.operationId, "operation_id");
    const projectId = optionalExternalIdentifier(request.projectId, "project_id");
    const capsule = await this._orchestratorClient.resolveCapsule(capsuleId, { signal });
    this._ensureLive();
    if (!ORCHESTRATOR_KINDS.has(capsule.capsuleKind)) {
      throw new WorkspaceRegistryError(
        "only durable orchestrator capsules have direct workspaces",
        "workspace.capsule_kind_unsupported"
      );
    }
    const identity = canonicalIdentity({
      capsuleId: capsule.capsuleId,
      sessionId: capsule.sessionId,
      operationId,
      projectId
    });
    const key = canonicalWorkspaceKey(identity);
    const existing = this._handles.get(key);
    if (existing) {
      existing.capsule = capsule;
      this._touch(existing);
      return existing;
    }
    this._makeHandleRoom();
    const handle = new WorkspaceHandle(identity, capsule, ++this._sequence);
    this._handles.set(key, handle);
    return handle;
  }

  ownResource(value, dispose) {
    this._ensureLive();
    const handle = this._resolveHandle(value);
    if (typeof dispose !== "function") throw new TypeError("dispose must be a function");
    if (handle.resources.size >= MAX_WORKSPACE_RESOURCES) {
      throw new WorkspaceCapacityError("workspace resource owner limit is exhausted");
    }
    let owned = true;
    const release = () => {
      if (!owned) return;
      owned = false;
      handle.resources.delete(release);
      dispose();
    };
    handle.resources.add(release);
    return release;
  }

  pin(value) {
    this._ensureLive();
    const handle = this._resolveHandle(value);
    if (handle.pinCount >= MAX_WORKSPACE_RESOURCES) {
      throw new WorkspaceCapacityError("workspace pin limit is exhausted");
    }
    handle.pinCount += 1;
    let held = true;
    return () => {
      if (!held) return;
      held = false;
      handle.pinCount -= 1;
    };
  }

  setDirty(value, dirty) {
    this._ensureLive();
    const handle = this._resolveHandle(value);
    if (typeof dirty !== "boolean") throw new TypeError("dirty must be boolean");
    handle.dirty = dirty;
  }

  async _directory(handle, epoch, signal) {
    const directory = await this._canvasClient.directory({
      ownerCapsuleId: handle.identity.capsuleId,
      sessionId: handle.identity.sessionId,
      includeDeleted: true,
      pageSize: CANVAS_DIRECTORY_PAGE_SIZE,
      maxPages: MAX_CANVAS_DIRECTORY_PAGES,
      signal
    });
    this._assertEpoch(handle, epoch);
    if (directory.truncated) {
      throw new WorkspaceCapacityError("Canvas directory exceeded the browser page bound");
    }
    return directory.summaries
      .map((item) => validateSummary(item))
      .filter((item) => exactScope(item, handle.identity));
  }

  _selectCanvas(handle, summaries, requestedCanvasId) {
    const eligible = summaries.filter((item) => item.lifecycle !== "deleted");
    if (requestedCanvasId !== null) {
      const requested = validateLocalIdentifier(requestedCanvasId, "canvas_id");
      const match = eligible.find((item) => item.canvas_id === requested);
      if (!match) {
        throw new WorkspaceRegistryError(
          "requested Canvas does not belong to this workspace",
          "workspace.canvas_not_found"
        );
      }
      return match;
    }
    if (handle.canvasId !== null) {
      const remembered = eligible.find((item) => item.canvas_id === handle.canvasId);
      if (remembered) return remembered;
    }
    const active = eligible.filter((item) => item.lifecycle === "active").sort(compareNewest);
    if (active.length) return active[0];
    const archived = eligible.filter((item) => item.lifecycle === "archived").sort(compareNewest);
    return archived[0] || null;
  }

  async _createDefault(handle, summaries, epoch, signal) {
    const tombstoneEpoch = summaries
      .filter((item) => item.lifecycle === "deleted")
      .sort((left, right) => left.canvas_id.localeCompare(right.canvas_id))
      .map((item) => [item.canvas_id, item.revision]);
    const seed = JSON.stringify([handle.key, tombstoneEpoch]);
    const commandId = `ws-default-v1-${await sha256Hex(seed, this._crypto)}`;
    this._assertEpoch(handle, epoch);
    const receipt = await this._canvasClient.create({
      ownerCapsuleId: handle.identity.capsuleId,
      sessionId: handle.identity.sessionId,
      operationId: handle.identity.operationId,
      projectId: handle.identity.projectId,
      name: DEFAULT_CANVAS_NAME,
      commandId,
      signal
    });
    this._assertEpoch(handle, epoch);
    if (receipt.lifecycle !== "active") {
      throw new WorkspaceRegistryError(
        "default Canvas creation did not return an active Canvas",
        "workspace.invalid_response"
      );
    }
    return receipt.canvas_id;
  }

  async _readSnapshot(handle, canvasId, epoch, signal) {
    const snapshot = assertSnapshotScope(
      await this._canvasClient.snapshot(canvasId, { signal }),
      handle.identity,
      canvasId
    );
    this._assertEpoch(handle, epoch);
    return snapshot;
  }

  async activate(
    selection,
    { canvasId = null, createDefault = true, signal = null } = {}
  ) {
    this._ensureLive();
    if (typeof createDefault !== "boolean") throw new TypeError("createDefault must be boolean");
    const requestedCanvasId = canvasId === null
      ? null
      : validateLocalIdentifier(canvasId, "canvas_id");
    const selectionEpoch = ++this._selectionEpoch;
    this._activationController?.abort();
    const controller = new AbortController();
    this._activationController = controller;
    const forwardAbort = () => controller.abort();
    if (signal?.aborted) controller.abort();
    else signal?.addEventListener("abort", forwardAbort, { once: true });
    let handle = null;
    try {
      handle = selection instanceof WorkspaceHandle
        ? this._resolveHandle(selection)
        : await this.open(selection, { signal: controller.signal });
      this._assertSelectionEpoch(selectionEpoch);
      // Fail before a lazy durable create if the requested hot workspace
      // cannot possibly fit while preserving dirty or pinned controllers.
      this._hotRoomCandidate(handle, this.activeHandle);
      const epoch = ++handle.epoch;
      handle.readController?.abort();
      handle.readController = controller;
      const summaries = await this._directory(handle, epoch, controller.signal);
      let selected = this._selectCanvas(handle, summaries, requestedCanvasId);
      let selectedCanvasId = selected?.canvas_id || null;
      if (selectedCanvasId === null && createDefault) {
        selectedCanvasId = await this._createDefault(
          handle,
          summaries,
          epoch,
          controller.signal
        );
      }
      const snapshot = selectedCanvasId === null
        ? null
        : await this._readSnapshot(
          handle,
          selectedCanvasId,
          epoch,
          controller.signal
        );
      this._assertSelectionEpoch(selectionEpoch);
      const previous = this.activeHandle;
      const hotCandidate = this._hotRoomCandidate(handle, previous);
      if (previous && previous !== handle) {
        if (hotCandidate === previous) {
          this._evictHot(previous);
        } else {
          this._suspendHandle(previous);
        }
      }
      if (hotCandidate !== null && hotCandidate !== previous) {
        this._evictHot(hotCandidate);
      }
      if (
        previous === handle &&
        handle.canvasId !== null &&
        handle.canvasId !== selectedCanvasId
      ) {
        this._cleanupResources(handle);
      }
      handle.canvasId = selectedCanvasId;
      handle.snapshot = snapshot;
      handle.hot = true;
      handle.active = true;
      handle.state = snapshot?.lifecycle === "archived" ? "archived" : "ready";
      this._activeKey = handle.key;
      this._touch(handle);
      return handle;
    } finally {
      signal?.removeEventListener("abort", forwardAbort);
      if (handle?.readController === controller) handle.readController = null;
      if (this._activationController === controller) this._activationController = null;
    }
  }

  async sync(value, { signal = null } = {}) {
    this._ensureLive();
    const handle = this._resolveHandle(value);
    if (!handle.hot || !handle.active || handle.canvasId === null || handle.snapshot === null) {
      throw new WorkspaceRegistryError("only the active hot Canvas can synchronize");
    }
    const epoch = handle.epoch;
    const controller = new AbortController();
    handle.readController?.abort();
    handle.readController = controller;
    const forwardAbort = () => controller.abort();
    if (signal?.aborted) controller.abort();
    else signal?.addEventListener("abort", forwardAbort, { once: true });
    try {
      const page = await this._canvasClient.events(handle.canvasId, {
        afterRevision: handle.snapshot.revision,
        expectedGeneration: handle.snapshot.generation,
        limit: CANVAS_EVENT_PAGE_SIZE,
        signal: controller.signal
      });
      this._assertEpoch(handle, epoch);
      const requiresSnapshot =
        page.resync_required ||
        page.has_more ||
        page.events.length > 0 ||
        page.generation !== handle.snapshot.generation ||
        page.current_revision !== handle.snapshot.revision;
      if (requiresSnapshot) {
        handle.snapshot = await this._readSnapshot(
          handle,
          handle.canvasId,
          epoch,
          controller.signal
        );
        handle.state = handle.snapshot.lifecycle === "archived" ? "archived" : "ready";
      }
      this._touch(handle);
      return handle;
    } finally {
      signal?.removeEventListener("abort", forwardAbort);
      if (handle.readController === controller) handle.readController = null;
    }
  }

  suspend(value) {
    this._ensureLive();
    this._cancelPendingActivation();
    const handle = this._resolveHandle(value);
    this._suspendHandle(handle);
  }

  suspendAll() {
    this._ensureLive();
    this._cancelPendingActivation();
    const errors = [];
    for (const handle of this._handles.values()) {
      try {
        this._suspendHandle(handle);
      } catch (error) {
        errors.push(error);
      }
    }
    this._activeKey = null;
    if (errors.length) throw new AggregateError(errors, "workspace suspension failed");
  }

  _disposeHandle(handle, force) {
    if (!force && (handle.dirty || handle.pinCount > 0)) {
      throw new WorkspaceCapacityError("dirty or pinned workspace cannot be disposed");
    }
    let cleanupError = null;
    try {
      this._suspendHandle(handle);
    } catch (error) {
      cleanupError = error;
    }
    handle.disposed = true;
    handle.hot = false;
    handle.snapshot = null;
    handle.state = "disposed";
    this._handles.delete(handle.key);
    if (this._activeKey === handle.key) this._activeKey = null;
    if (cleanupError) throw cleanupError;
  }

  dispose(value, { force = false } = {}) {
    this._ensureLive();
    if (typeof force !== "boolean") throw new TypeError("force must be boolean");
    this._cancelPendingActivation();
    this._disposeHandle(this._resolveHandle(value), force);
  }

  disposeAll() {
    if (this._disposed) return;
    this._cancelPendingActivation();
    const errors = [];
    for (const handle of Array.from(this._handles.values())) {
      try {
        this._disposeHandle(handle, true);
      } catch (error) {
        errors.push(error);
      }
    }
    if (this._ownsCanvasClient) {
      try {
        this._canvasClient.dispose();
      } catch (error) {
        errors.push(error);
      }
    }
    this._disposed = true;
    if (errors.length) throw new AggregateError(errors, "workspace registry disposal failed");
  }
}

export const WORKSPACE_REGISTRY_LIMITS = Object.freeze({
  maxHandles: MAX_WORKSPACE_HANDLES,
  maxHot: MAX_HOT_WORKSPACES,
  maxResourcesPerWorkspace: MAX_WORKSPACE_RESOURCES,
  maxCanvasDirectoryPages: MAX_CANVAS_DIRECTORY_PAGES,
  canvasDirectoryPageSize: CANVAS_DIRECTORY_PAGE_SIZE,
  canvasEventPageSize: CANVAS_EVENT_PAGE_SIZE,
  maxLocalIdCharacters: MAX_LOCAL_ID_CHARACTERS
});
