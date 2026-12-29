import {humanError, errorState, technicalErrorDetails} from "./ui-states.js";
"use strict";

import { browserToolsDraft, renderBrowserTools, renderBrowserResearch } from "./canvas-browser-tools.js";
import { createManagedPreview, renderWebBundleHandoff, MANAGED_PREVIEW_MEDIA_TYPE } from "./canvas-managed-preview.js";
import {
  autoLayoutCanvasNodes,
  classifyArtifact,
  classifyUrl,
  formatBytes,
  isSameOriginOrLocalMediaUrl,
  isTextReadableArtifact,
  renderDirectUrlMedia,
  renderMarkdown,
  renderRichArtifact,
  safeHref
} from "./canvas-renderers.js";

const NODE_KINDS = Object.freeze(["note", "artifact", "document", "url"]);
const ARTIFACT_ID = /^sha256:[0-9a-f]{64}$/;
const LOCAL_ID = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,95}$/;
const MAX_RENDER_COORDINATE = 100_000;
const MAX_RENDER_SIZE = 1_200;
const MIN_RENDER_SIZE = 72;

export const CANVAS_WORKSPACE_LIMITS = Object.freeze({
  maximumRenderCoordinate: MAX_RENDER_COORDINATE,
  maximumRenderSize: MAX_RENDER_SIZE,
  minimumRenderSize: MIN_RENDER_SIZE
});

export class CanvasWorkspaceError extends Error {
  constructor(message, code = "canvas_workspace.invalid_state") {
    super(message);
    this.name = "CanvasWorkspaceError";
    this.code = code;
  }
}

// S4-P2-04: the local-media bearer token lives in module memory only. It is never
// written to sessionStorage, and is dropped on Forget, pagehide and unload. The
// endpoint has no hard-coded port: it comes from runtime config or the user.
const LOCAL_MEDIA_BASE_URL_KEY = "ar.canvas.mediaBaseUrl";
const LEGACY_LOCAL_MEDIA_TOKEN_KEY = "ar.canvas.mediaToken";
const localMediaSession = { token: "" };
let localMediaUnloadHooked = false;

function forgetLegacyLocalMediaToken() {
  try { globalThis.sessionStorage?.removeItem(LEGACY_LOCAL_MEDIA_TOKEN_KEY); } catch { /* storage unavailable */ }
}

function hookLocalMediaUnload() {
  if (localMediaUnloadHooked) return;
  const target = typeof window !== "undefined" ? window : globalThis;
  if (typeof target?.addEventListener !== "function") return;
  target.addEventListener("pagehide", clearLocalMediaToken);
  target.addEventListener("beforeunload", clearLocalMediaToken);
  localMediaUnloadHooked = true;
}

export function localMediaToken() {
  return localMediaSession.token;
}

export function setLocalMediaToken(value) {
  localMediaSession.token = String(value ?? "");
  if (localMediaSession.token) hookLocalMediaUnload();
  forgetLegacyLocalMediaToken();
}

export function clearLocalMediaToken() {
  localMediaSession.token = "";
  forgetLegacyLocalMediaToken();
}

export function defaultLocalMediaBaseUrl(deps = {}) {
  try {
    const saved = globalThis.sessionStorage?.getItem(LOCAL_MEDIA_BASE_URL_KEY);
    if (saved) return saved;
  } catch { /* storage unavailable */ }
  const configured = typeof deps?.localMediaBaseUrl === "function" ? deps.localMediaBaseUrl() : deps?.localMediaBaseUrl;
  return typeof configured === "string" ? configured.trim() : "";
}

function element(tag, className = "", text = null) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== null) node.textContent = String(text);
  return node;
}

function clamp(value, minimum, maximum) {
  return Math.min(maximum, Math.max(minimum, value));
}

function finite(value, fallback = 0) {
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : fallback;
}

function human(value) {
  const labels={artifact:"File",document:"Page",url:"Link",note:"Note"};
  if(Object.hasOwn(labels,value))return labels[value];
  return String(value || "unknown").replaceAll("_", " ");
}

function assertNode(node) {
  if (!node || typeof node !== "object" || !NODE_KINDS.includes(node.node_kind)) {
    throw new CanvasWorkspaceError("Canvas node kind is unsupported");
  }
  return node;
}

export function projectCanvasNode(node) {
  const selected = assertNode(node);
  const x = clamp(selected.x, -MAX_RENDER_COORDINATE, MAX_RENDER_COORDINATE);
  const y = clamp(selected.y, -MAX_RENDER_COORDINATE, MAX_RENDER_COORDINATE);
  const width = clamp(selected.width, MIN_RENDER_SIZE, MAX_RENDER_SIZE);
  const height = clamp(selected.height, MIN_RENDER_SIZE, MAX_RENDER_SIZE);
  return Object.freeze({
    x,
    y,
    width,
    height,
    clipped:
      x !== selected.x || y !== selected.y ||
      width !== selected.width || height !== selected.height
  });
}

export function fitCanvasViewport(nodes, width, height) {
  if (!Array.isArray(nodes) || !Number.isFinite(width) || !Number.isFinite(height) || width < 48 || height < 48) {
    throw new CanvasWorkspaceError("Canvas is too small to fit content; enlarge the workspace first.");
  }
  if (!nodes.length) return { x: 24, y: 24, zoom: 1 };
  const bounds = nodes.map(projectCanvasNode);
  const left = Math.min(...bounds.map(n => n.x)), top = Math.min(...bounds.map(n => n.y));
  const right = Math.max(...bounds.map(n => n.x + n.width)), bottom = Math.max(...bounds.map(n => n.y + n.height));
  const zoom = clamp(Math.min(1, (width - 48) / (right - left), (height - 48) / (bottom - top)), 0.01, 1);
  return { x: Math.round(((width - (right - left) * zoom) / 2 - left * zoom) * 100) / 100,
    y: Math.round(((height - (bottom - top) * zoom) / 2 - top * zoom) * 100) / 100, zoom };
}

export function canvasIncidentRemoval(snapshot, nodeId) {
  if (!snapshot || !Array.isArray(snapshot.edges) || !Array.isArray(snapshot.groups)) {
    throw new TypeError("snapshot graph is invalid");
  }
  if (typeof nodeId !== "string" || !LOCAL_ID.test(nodeId)) {
    throw new TypeError("nodeId is invalid");
  }
  return Object.freeze({
    edgeIds: snapshot.edges
      .filter((edge) => edge.source_node_id === nodeId || edge.target_node_id === nodeId)
      .map((edge) => edge.edge_id)
      .sort(),
    groupIds: snapshot.groups
      .filter((group) => group.node_ids.includes(nodeId))
      .map((group) => group.group_id)
      .sort()
  });
}

export function makeCanvasNode({
  nodeId,
  kind,
  referenceId = "",
  referenceRevision = "",
  label = "",
  annotation = "",
  x = 24,
  y = 24,
  width = 320,
  height = 180,
  zIndex = 0,
  provenanceLabels = [],
  permissionLabels = []
}) {
  if (!NODE_KINDS.includes(kind)) throw new TypeError("kind is unsupported");
  if (typeof nodeId !== "string" || !LOCAL_ID.test(nodeId)) {
    throw new TypeError("nodeId is invalid");
  }
  const selectedReference = kind === "note" ? null : String(referenceId).trim();
  if (kind === "artifact" && !ARTIFACT_ID.test(selectedReference)) {
    throw new TypeError("Artifact nodes require a sha256 artifact identity");
  }
  if (kind !== "note" && selectedReference.length === 0) {
    throw new TypeError(`${human(kind)} nodes require a reference`);
  }
  if (kind === "document" && !LOCAL_ID.test(selectedReference)) {
    throw new TypeError("Enter a valid document ID.");
  }
  if (kind === "url") {
    let parsed;
    try { parsed = new URL(selectedReference); } catch (_error) {
      throw new TypeError("URL nodes require a valid public HTTP(S) reference");
    }
    if (!["http:", "https:"].includes(parsed.protocol) || !parsed.host || parsed.username || parsed.password) {
      throw new TypeError("URL nodes require a valid public HTTP(S) reference");
    }
  }
  return {
    schema_version: 1,
    node_id: nodeId,
    node_kind: kind,
    reference_id: selectedReference,
    reference_revision: referenceRevision === "" ? null : String(referenceRevision),
    label: String(label),
    annotation: String(annotation),
    x: finite(x),
    y: finite(y),
    width: finite(width, 320),
    height: finite(height, 180),
    z_index: Number.parseInt(zIndex, 10) || 0,
    provenance_labels: [...provenanceLabels],
    permission_labels: [...permissionLabels]
  };
}

function field(labelText, control, hint = "") {
  const wrapper = element("label", "canvas-editor-field");
  wrapper.append(element("span", "canvas-editor-label", labelText), control);
  if (hint) wrapper.append(element("small", "canvas-editor-hint", hint));
  return wrapper;
}

function input(value, { type = "text", min = null, max = null, step = null, maxLength = null } = {}) {
  const control = element("input", "canvas-input");
  control.type = type;
  control.value = String(value ?? "");
  if (min !== null) control.min = String(min);
  if (max !== null) control.max = String(max);
  if (step !== null) control.step = String(step);
  if (maxLength !== null) control.maxLength = maxLength;
  return control;
}

function textarea(value, maxLength = 4096) {
  const control = element("textarea", "canvas-input canvas-textarea");
  control.value = String(value ?? "");
  control.maxLength = maxLength;
  control.rows = 4;
  return control;
}

function button(label, className = "button secondary") {
  const control = element("button", className, label);
  control.type = "button";
  return control;
}

function statusPanel(kicker, heading, message, tone = "") {
  const panel = element("section", `canvas-workspace-status ${tone}`.trim());
  panel.append(
    element("span", "panel-kicker", kicker),
    element("h2", "", heading),
    element("p", "", message)
  );
  return panel;
}

function parseLabelList(value) {
  const values = String(value || "")
    .split(",")
    .map((item) => item.trim())
    .filter(Boolean);
  if (new Set(values).size !== values.length) throw new TypeError("Labels must be unique");
  return values;
}

function safeError(error) {
  return humanError(error,{fallback:"This Canvas action could not be completed."}).message;
}
function canvasError(error,readOnly=false) {
  if(typeof error === "string") return element("p","inline-error",error);
  return errorState(error,{element,readOnly,fallback:"This Canvas action could not be completed."});
}

function nodeTitle(node) {
  if (!node.label && node.node_kind === "artifact" && node.provenance_labels?.includes("web-preview")) return "Untitled app";
  return node.label || ({note: "Untitled note", artifact: "Untitled file", document: "Untitled page", web_preview: "Untitled app", url: "Untitled link"})[node.node_kind] || "Untitled item";
}

export function renderCanvasFileHandoff({ draft, busy, inspect, attach, onError }) {
  const panel = element("details", "canvas-companion-add");
  panel.open = draft.open;
  panel.addEventListener("toggle", () => { if (panel.isConnected) draft.open = panel.open; });
  panel.append(element("summary", "", draft.experimentId ? "Add file from workspace copy" : "Add workspace file"));
  const controls = element("div", "canvas-companion-form");
  const path = input(draft.path, { maxLength: 1024 }); path.setAttribute("aria-label", "Workspace file");
  path.placeholder = "reports/result.md"; path.disabled = busy;
  const copy = input(draft.experimentId || "", { maxLength: 256 }); copy.setAttribute("aria-label", "Workspace copy ID (optional)"); copy.disabled = busy;
  const label = input(draft.label, { maxLength: 120 }); label.setAttribute("aria-label", "File label"); label.disabled = busy;
  label.addEventListener("input", () => { draft.label = label.value; });
  const check = button("Inspect file"); check.disabled = busy;
  const save = button("Add file to Canvas", "button primary"); save.disabled = busy || !draft.review;
  let reviewInfo = null;
  const changed = () => { draft.review = null; draft.expectedSha256 = null; save.disabled = true; if (reviewInfo) reviewInfo.hidden = true; };
  path.addEventListener("input", () => { draft.path = path.value; changed(); });
  copy.addEventListener("input", () => { draft.experimentId = copy.value; changed(); });
  check.addEventListener("click", () => Promise.resolve().then(inspect).catch(onError));
  save.addEventListener("click", () => Promise.resolve().then(attach).catch(onError));
  controls.append(field("Workspace file", path, "One nonempty file, up to 16 MiB. The original stays unchanged."),
    field("Workspace copy ID (optional)", copy, "Leave empty for Rocko's managed workspace. A copy requires permission to read its current saved files."), field("Label (optional)", label));
  if (draft.review) {
    reviewInfo = element("p", "canvas-notice", `${draft.review.path} - ${draft.review.size_bytes.toLocaleString()} bytes - ${draft.review.media_type} - SHA-256 ${draft.review.sha256}${draft.review.experiment_id ? ` - Copy ${draft.review.experiment_id}. Current bytes; no earlier approval is claimed.` : ""}`);
    controls.append(reviewInfo);
  }
  const actions = element("div", "canvas-editor-actions"); actions.append(check, save); controls.append(actions);
  panel.append(controls);
  return panel;
}

function createRenderer(deps) {
  return function renderCanvasWorkspace({ host = null, compact = false } = {}) {
    const selectedArtifactId = typeof deps.selectedArtifactId === "function" ? deps.selectedArtifactId() : null;
    const hasSelectedArtifact = ARTIFACT_ID.test(String(selectedArtifactId || ""));
    const root = element("section", "orchestrator-workspace-stack");
    const target = element("div", "canvas-workspace-mount");
    if (host) host.replaceChildren(target);
    else {
      root.append(deps.orchestratorSelector(), target);
      deps.panel().replaceChildren(root);
    }

    const state = {
      mounted: true,
      suspended: false,
      status: "loading",
      error: null,
      notice: null,
      busy: false,
      handle: null,
      documentClient: null,
      snapshot: null,
      browserAvailability: null,
      browserAvailabilityLoading: false,
      browserViewportWidth: "1280",
      browserViewportHeight: "800",
      browserDevice: "",
      browserDevices: [],
      selectedNodeId: null,
      editor: "selection",
      settingsOpen: false,
      nodeEditorOpen: new Set(),
      addKind: hasSelectedArtifact ? "artifact" : "note",
      archiveConfirmed: false,
      deleteConfirmation: "",
      artifact: { id: null, status: "idle", detail: null, text: null, truncated: false, error: null },
      browser: {
        status: "idle", sessionId: null, nodeId: null, policy: null, url: null, title: null,
        snapshot: null, screenshotArtifactId: null, error: null
      }
    };
    let activationController = new AbortController();
    let artifactController = null;
    let browserController = null;
    let browserClosePromise = null;
    let unsubscribe = () => {};
    let releaseDocument = () => {};
    const cleanups = new Set();
    const managedPreview = createManagedPreview({
      invoke: (...args) => deps.applicationClient.invoke(...args),
      reportError: (...args) => deps.reportError(...args)
    });
    let syncError = null;
    let browserDetailsOpen = false;
    let browserTools = browserToolsDraft();
    let companionDraft = { open: false, kind: "url", title: "", content: "" };
    const artifactMetaCache = new Map();
    const artifactMetaInflight = new Set();
    let wheelCommitTimer = null;
    let liveBrowserState = { busy: false, open: false, url: "", title: "", error: null, notice: null };
    async function openLiveBrowser(url) {
      if (liveBrowserState.busy || state.suspended) return;
      liveBrowserState = { ...liveBrowserState, busy: true, error: null, notice: "Opening Live Browser…" };
      draw();
      try {
        const res = await deps.applicationClient.invoke("/canvases/actions", {
          method: "POST",
          body: { action: "live_browser.open", url },
          timeoutMs: 30_000,
          signal: activationController.signal
        });
        if (!state.mounted) return;
        liveBrowserState = {
          busy: false, open: true,
          url: res.url || url, title: res.title || "",
          error: null, notice: "Live Browser open (Microsoft Edge WebView2 · interactive, persistent profile)."
        };
      } catch (error) {
        if (!state.mounted || error?.name === "AbortError") return;
        liveBrowserState = { ...liveBrowserState, busy: false, error: safeError(error), notice: null };
      } finally {
        if (state.mounted) draw();
      }
    }
    async function captureLiveBrowserToCanvas(anchorNode = null) {
      if (liveBrowserState.busy || state.busy || state.suspended || state.snapshot?.lifecycle !== "active") return;
      liveBrowserState = { ...liveBrowserState, busy: true, error: null, notice: "Capturing Live Browser screenshot…" };
      draw();
      try {
        const res = await deps.applicationClient.invoke("/canvases/actions", {
          method: "POST",
          body: { action: "live_browser.capture" },
          timeoutMs: 25_000,
          signal: activationController.signal
        });
        if (!state.mounted) return;
        const count = state.snapshot.nodes.length;
        const shotNode = makeCanvasNode({
          nodeId: deps.makeIdentity("node"),
          kind: "artifact",
          referenceId: res.artifact_id,
          label: (res.title ? `${res.title} (Live Browser)` : "Live Browser screenshot").slice(0, 110),
          annotation: res.url ? `Captured from Live Browser: ${res.url}` : "Captured from Live Browser",
          x: anchorNode ? anchorNode.x + 36 : 32 + (count % 3) * 388,
          y: anchorNode ? anchorNode.y + anchorNode.height + 28 : 32 + Math.floor(count / 3) * 308,
          width: 440,
          height: 300,
          zIndex: count,
          provenanceLabels: ["live-browser", "screenshot"]
        });
        liveBrowserState = { ...liveBrowserState, busy: false, error: null, notice: "Screenshot pinned to Canvas." };
        pendingNodeId = shotNode.node_id;
        mutate({ upsertNodes: [shotNode] }, "Live Browser screenshot pinned to Canvas.");
      } catch (error) {
        if (!state.mounted || error?.name === "AbortError") return;
        liveBrowserState = { ...liveBrowserState, busy: false, error: safeError(error), notice: null };
        draw();
      }
    }
    async function closeLiveBrowser() {
      if (liveBrowserState.busy) return;
      liveBrowserState = { ...liveBrowserState, busy: true, error: null };
      draw();
      try {
        await deps.applicationClient.invoke("/canvases/actions", {
          method: "POST",
          body: { action: "live_browser.close" },
          timeoutMs: 15_000
        });
      } catch { /* ignore close error */ }
      if (state.mounted) {
        liveBrowserState = { busy: false, open: false, url: "", title: "", error: null, notice: "Live Browser closed." };
        draw();
      }
    }
    const localMediaDraft = {
      open: false,
      baseUrl: defaultLocalMediaBaseUrl(deps),
      get token() { return localMediaToken(); },
      set token(value) { setLocalMediaToken(value); },
      query: "",
      kind: "photo",
      busy: false,
      error: null,
      notice: null,
      items: []
    };
    const webHandoffDraft = { open: false, label: "", experimentId: "", paths: "index.html\ngame.js", entrypoint: "index.html", files: null };
    const fileHandoffDraft = { open: false, path: "", label: "", experimentId: "", expectedSha256: null, review: null };
    const selectedFile = !compact ? deps.takeWorkspaceFile?.() : null;
    if (selectedFile) {
      Object.assign(fileHandoffDraft, { open: true, path: selectedFile.path, experimentId: selectedFile.experiment_id, expectedSha256: selectedFile.expected_sha256 });
      state.editor = "add"; state.addKind = "artifact";
    }
    let pendingNodeId = null;
    let synchronizing = false;
    let nextSyncAt = 0;
    let syncFailures = 0;
    async function synchronize() {
      if (!compact || synchronizing || Date.now() < nextSyncAt) return;
      if (!state.mounted || state.suspended || state.busy || !state.documentClient) return;
      // Do not replace a reader's form or interrupt a page interaction.
      if (target.contains(document.activeElement) && document.activeElement.matches("input,textarea,select")) return;
      if (!["idle", "ready", "error"].includes(state.browser.status)) return;
      synchronizing = true;
      try {
        await state.documentClient.checkForChanges({ signal: activationController.signal });
        syncFailures = 0;
        if (syncError !== null) { syncError = null; draw(); }
      } catch (error) {
        if (!state.mounted || state.suspended || error?.name === "AbortError") return;
        syncFailures = Math.min(3, syncFailures + 1);
        syncError = "Updates paused. Retrying connection...";
        report("Canvas live update", error);
        draw();
      } finally {
        nextSyncAt = Date.now() + Math.min(20000, 2500 * (2 ** syncFailures));
        synchronizing = false;
      }
    }

    const report = (context, error) => {
      if (error?.name === "AbortError") return;
      deps.reportError(context, error);
    };

    function exactSnapshot(snapshot) {
      const identity = state.handle?.identity;
      if (
        !identity || snapshot.canvas_id !== state.handle.canvasId ||
        snapshot.owner_capsule_id !== identity.capsuleId ||
        snapshot.session_id !== identity.sessionId ||
        snapshot.operation_id !== identity.operationId ||
        snapshot.project_id !== identity.projectId
      ) {
        throw new CanvasWorkspaceError("Canvas snapshot crossed the selected workspace boundary");
      }
      return snapshot;
    }

    function setBusy(value, notice = null) {
      state.busy = value;
      state.notice = notice;
      draw();
    }

    async function mutate(changes, success, { viewportAction = false } = {}) {
      if (state.busy || state.suspended || !state.documentClient || state.snapshot?.lifecycle !== "active") return;
      state.busy = true;
      state.error = null;
      state.notice = "Saving Canvas...";
      draw();
      try {
        await state.documentClient.apply({
          commandId: deps.makeIdentity("canvas-apply"),
          changes,
          signal: activationController.signal
        });
        if (!state.mounted || state.suspended) return;
        state.notice = success;
        companionDraft = { open: false, kind: "url", title: "", content: "" };
        deps.notify(success);
      } catch (error) {
        if (!state.mounted || error?.name === "AbortError") return;
        pendingNodeId = null;
        state.error = viewportAction && (error?.status === 409 || error?.code === "canvases.conflict")
          ? "Canvas changed. The view was refreshed; try Fit content again."
          : viewportAction && error?.status === 403
            ? "Changing this Canvas view requires edit access. You can still inspect its contents."
            : safeError(error);
        report("Canvas mutation", error);
      } finally {
        if (state.mounted) {
          state.busy = false;
          draw();
        }
      }
    }

    async function webHandoff(publish = false) {
      if (state.busy || state.suspended || state.snapshot?.lifecycle !== "active") return;
      const current = state.snapshot;
      const experimentId = webHandoffDraft.experimentId.trim();
      const paths = webHandoffDraft.paths.split(/\r?\n/).map(path => path.trim()).filter(Boolean);
      if (!experimentId || !paths.length || paths.length > 32 || new Set(paths).size !== paths.length) throw new Error("Choose a workspace copy and 1–32 different files within it.");
      if (publish && !webHandoffDraft.files) throw new Error("Inspect the app files before publishing.");
      state.busy = true; state.error = null; state.notice = publish ? "Publishing verified app files…" : "Inspecting app files…"; draw();
      try {
        if (!publish) {
          const files = []; let size = 0;
          for (const path of paths) {
            const reviewed = await deps.applicationClient.invoke("/canvases/preview", {
              method: "POST", signal: activationController.signal,
              body: { action: "inspect_workspace_file", canvas_id: current.canvas_id, experiment_id: experimentId, path }
            });
            if (!state.mounted || state.suspended) return;
            if (reviewed.path !== path || reviewed.experiment_id !== experimentId || !/^[a-f0-9]{64}$/.test(reviewed.sha256) || !Number.isSafeInteger(reviewed.size_bytes) || reviewed.size_bytes <= 0 || reviewed.size_bytes > 2 * 1024 * 1024) throw new Error("App file inspection exceeded its bounds or changed identity.");
            size += reviewed.size_bytes;
            if (size > 8 * 1024 * 1024) throw new Error("App preview exceeds 8 MiB total.");
            files.push({ path, sha256: reviewed.sha256 });
          }
          webHandoffDraft.files = files; state.notice = "Files checked. Ready to add this app.";
        } else {
          const nodeId = deps.makeIdentity("node");
          const receipt = await deps.applicationClient.invoke("/canvases/actions", {
            method: "POST", signal: activationController.signal,
            body: { action: "preview.publish", canvas_id: current.canvas_id,
              expected_revision: current.revision, expected_change_token: current.change_token,
              command_id: deps.makeIdentity("canvas-web-preview"), node_id: nodeId,
              experiment_id: experimentId, entrypoint: webHandoffDraft.entrypoint.trim(), files: webHandoffDraft.files,
              ...(webHandoffDraft.label.trim() ? {label: webHandoffDraft.label.trim()} : {}) }
          });
          if (!state.mounted || state.suspended) return;
          if (receipt.canvas_id !== current.canvas_id || receipt.node_id !== nodeId || receipt.experiment_id !== experimentId || !ARTIFACT_ID.test(receipt.artifact_id)) throw new Error("App preview receipt changed identity.");
          state.selectedNodeId = nodeId; pendingNodeId = nodeId;
          await state.documentClient.refresh({ signal: activationController.signal });
          webHandoffDraft.files = null; webHandoffDraft.open = false;
          state.editor = "selection"; state.notice = "Playable app bundle added to Canvas.";
        }
      } catch (error) {
        webHandoffDraft.files = null;
        if (error?.name !== "AbortError") { state.error = error; report("Canvas app handoff", error); }
      } finally { state.busy = false; if (state.mounted) draw(); }
    }

    async function fileHandoff(attach = false) {
      if (state.busy || state.suspended || state.snapshot?.lifecycle !== "active") return;
      if (attach && !fileHandoffDraft.review) throw new Error("Inspect the file before adding it.");
      const current = state.snapshot;
      const experimentId = (fileHandoffDraft.experimentId || "").trim();
      const path = fileHandoffDraft.path.trim();
      const reviewed = fileHandoffDraft.review;
      if (attach && (reviewed.path !== path || (reviewed.experiment_id || "") !== experimentId)) throw new Error("Inspect the selected file before adding it.");
      state.busy = true; state.error = null; state.notice = attach ? "Adding verified file..." : "Inspecting workspace file..."; draw();
      try {
        const nodeId = attach ? deps.makeIdentity("node") : null;
        const result = await deps.applicationClient.invoke(attach ? "/canvases/actions" : "/canvases/preview", {
          method: "POST", signal: activationController.signal,
          body: attach ? { action: "attach", canvas_id: current.canvas_id, expected_revision: current.revision,
            expected_change_token: current.change_token, command_id: deps.makeIdentity("canvas-attach"), node_id: nodeId,
            workspace_path: reviewed.path, expected_sha256: reviewed.sha256,
            ...(experimentId ? { experiment_id: experimentId } : {}),
            ...(fileHandoffDraft.label.trim() ? { label: fileHandoffDraft.label.trim() } : {}) }
            : { action: "inspect_workspace_file", canvas_id: current.canvas_id, path, ...(experimentId ? { experiment_id: experimentId } : {}) }
        });
        if (!state.mounted || state.suspended) return;
        if ((result.experiment_id || "") !== experimentId) throw new Error("Workspace copy identity changed.");
        if (attach) {
          if (result.canvas_id !== current.canvas_id || result.node_id !== nodeId || result.artifact_id !== fileHandoffDraft.review.artifact_id || result.content_exposed_as_path !== false) throw new Error("Canvas file receipt is invalid.");
          state.selectedNodeId = nodeId; pendingNodeId = nodeId;
          await state.documentClient.refresh({ signal: activationController.signal });
          fileHandoffDraft.review = null; fileHandoffDraft.open = false; fileHandoffDraft.expectedSha256 = null;
          state.editor = "selection"; state.notice = "File added to Canvas.";
        } else {
          if (!ARTIFACT_ID.test(result.artifact_id || "") || result.artifact_id !== `sha256:${result.sha256}` || !Number.isSafeInteger(result.size_bytes) || result.size_bytes <= 0 || result.size_bytes > 16 * 1024 * 1024 || typeof result.path !== "string" || typeof result.media_type !== "string") throw new Error("Workspace file review is invalid.");
          if (result.path !== path) throw new Error("The inspected file does not match the selected path.");
          if (fileHandoffDraft.expectedSha256 && result.sha256 !== fileHandoffDraft.expectedSha256) throw new Error("The file changed since it was opened. Open the current copy file again before adding it.");
          fileHandoffDraft.review = result; state.notice = "Current file ready to add. Its hash identifies these bytes, not an earlier review approval.";
        }
      } catch (error) {
        if (!state.mounted || error?.name === "AbortError") return;
        fileHandoffDraft.review = null;
        if (error?.status === 409) {
          await state.documentClient.refresh({ signal: activationController.signal });
          state.error = "The file or Canvas changed. Inspect the file again before adding it.";
        } else state.error = error;
      } finally {
        if (state.mounted) { state.busy = false; draw(); }
      }
    }

    function fileHandoffPanel() {
      const wrapper = element("div");
      const busy = state.busy || state.snapshot.lifecycle !== "active";
      const onError = error => { state.error = error; draw(); };
      wrapper.append(renderCanvasFileHandoff({ draft: fileHandoffDraft, busy,
        inspect: () => fileHandoff(), attach: () => fileHandoff(true), onError }),
        renderWebBundleHandoff({ draft: webHandoffDraft, busy,
          inspect: () => webHandoff(), publish: () => webHandoff(true), onError }));
      return wrapper;
    }

    async function transitionLifecycle(lifecycle, { confirmation = null, success }) {
      if (state.busy || state.suspended || !state.documentClient || !state.snapshot) return;
      state.busy = true;
      state.error = null;
      state.notice = `Applying the exact ${lifecycle} lifecycle transition...`;
      draw();
      try {
        if (lifecycle !== "active" && state.browser.sessionId !== null) {
          await closeBrowserSession({ redraw: false });
        }
        await state.documentClient.transition({
          lifecycle,
          commandId: deps.makeIdentity("canvas-lifecycle"),
          confirmation,
          signal: activationController.signal
        });
        if (!state.mounted || state.suspended) return;
        state.archiveConfirmed = false;
        state.deleteConfirmation = "";
        state.notice = success;
        deps.notify(success);
      } catch (error) {
        if (!state.mounted || error?.name === "AbortError") return;
        state.error = error;
        report("Canvas lifecycle", error);
      } finally {
        if (state.mounted) {
          state.busy = false;
          draw();
        }
      }
    }

    async function refresh() {
      if (state.busy || state.suspended || !state.documentClient) return;
      setBusy(true, "Refreshing Canvas...");
      try {
        await state.documentClient.checkForChanges({ signal: activationController.signal });
        if (state.mounted && !state.suspended) { state.notice = "Canvas is up to date."; syncError = null; }
      } catch (error) {
        if (!state.mounted || error?.name === "AbortError") return;
        state.error = error;
        report("Canvas synchronization", error);
      } finally {
        if (state.mounted) {
          state.busy = false;
          draw();
        }
      }
    }

    function resetArtifactPreview() {
      artifactController?.abort();
      artifactController = null;
      state.artifact = { id: null, status: "idle", detail: null, text: null, truncated: false, error: null };
    }

    function browserResult(value, field) {
      if (value === null || typeof value !== "object" || Array.isArray(value)) {
        throw new CanvasWorkspaceError(`${field} response is invalid`);
      }
      return value;
    }

    async function closeBrowserSession({ redraw = true } = {}) {
      if (browserClosePromise !== null) return browserClosePromise;
      browserController?.abort();
      browserController = null;
      const sessionId = state.browser.sessionId;
      if (sessionId === null) {
        browserTools = browserToolsDraft();
        if (browserClosePromise !== null) return browserClosePromise;
        state.browser = { status: "idle", sessionId: null, nodeId: null, policy: null, url: null, title: null, snapshot: null, screenshotArtifactId: null, error: null };
        if (redraw && state.mounted) draw();
        return true;
      }
      state.browser.status = "closing";
      if (redraw && state.mounted) draw();
      const close = deps.applicationClient.invoke("/browser/actions", {
        method: "POST",
        body: { action: "session.close", session_id: sessionId },
        timeoutMs: 15_000
      }).then((receipt) => {
        const value = browserResult(receipt, "browser close");
        if (value.session_id !== sessionId || value.closed !== true || value.clean !== true) {
          throw new CanvasWorkspaceError("Browser session did not return a clean close receipt");
        }
        state.browser = { status: "idle", sessionId: null, nodeId: null, policy: null, url: null, title: null, snapshot: null, screenshotArtifactId: null, error: null };
        return true;
      }).catch((error) => {
        state.browser.status = "error";
        state.browser.error = `Browser close could not be confirmed. Retry Close browser. ${safeError(error)}`;
        report("Canvas browser cleanup", error);
        return false;
      }).finally(() => {
        if (browserClosePromise === close) browserClosePromise = null;
        if (redraw && state.mounted) draw();
      });
      browserClosePromise = close;
      return close;
    }

    async function browserCall(body, { status = "working" } = {}) {
      if (state.suspended) return null;
      browserController?.abort();
      browserController = new AbortController();
      const selected = browserController;
      state.browser.status = status;
      state.browser.error = null;
      draw();
      try {
        const result = await deps.applicationClient.invoke(["manifest.compile", "manifest.preview"].includes(body.action) ? "/canvases/preview" : "/browser/actions", {
          method: "POST",
          body,
            timeoutMs: ["vision.describe", "vision.locate"].includes(body.action) ? 150_000 : body.action === "research" ? 125_000 : 30_000,
          // A session-open response must be received so a late session can be closed.
          ...(body.action === "session.open" ? {} : { signal: selected.signal })
        });
        if (!state.mounted || state.suspended || selected !== browserController) {
          if (body.action === "session.open" && typeof result?.session_id === "string") {
            await deps.applicationClient.invoke("/browser/actions", {
              method: "POST", body: { action: "session.close", session_id: result.session_id }, timeoutMs: 15000
            }).catch((error) => report("Canvas late browser cleanup", error));
          }
          return null;
        }
        return browserResult(result, "browser control");
      } catch (error) {
        if (!state.mounted || error?.name === "AbortError" || selected !== browserController) return null;
        state.browser.status = "error";
        state.browser.error = safeError(error);
        report("Canvas browser control", error);
        draw();
        return null;
      }
    }

    async function browserSnapshot() {
      if (state.browser.sessionId === null) return;
      const result = await browserCall({
        action: "snapshot",
        session_id: state.browser.sessionId,
        include_text: true,
        max_nodes: 120,
        max_text_bytes: 16_384,
        timeout_seconds: 20
      }, { status: "snapshotting" });
      if (!result) return;
      if (
        result.schema_version !== 1 || !Array.isArray(result.nodes) ||
        result.nodes.length > 120 || result.node_count !== result.nodes.length ||
        typeof result.refs_generation !== "number" || typeof result.truncated !== "boolean"
      ) throw new CanvasWorkspaceError("Browser semantic snapshot violates its bound");
      state.browser.snapshot = result;
      state.browser.url = result.url;
      state.browser.title = result.title;
      state.browser.status = "ready";
      draw();
    }

    async function openBrowser(node, policy = "public", confirmPrivate = false) {
      if (node.node_kind !== "url" || state.browser.status === "opening") return;
      if (policy === "private_exact" && confirmPrivate !== true) {
        throw new CanvasWorkspaceError("Private navigation requires explicit confirmation of an exactly configured origin");
      }
      const width = Number(state.browserViewportWidth);
      const height = Number(state.browserViewportHeight);
      if (!Number.isSafeInteger(width) || width < 320 || width > 1920 ||
          !Number.isSafeInteger(height) || height < 240 || height > 1080) {
        throw new CanvasWorkspaceError("Browser page size must be 320–1920 px wide and 240–1080 px high");
      }
      if (!await closeBrowserSession({ redraw: false })) return;
      if (!state.mounted || state.suspended) return;
      const opened = await browserCall({
        action: "session.open",
        ...(state.browserDevice ? { device: state.browserDevice } : { viewport: { width, height } })
      }, { status: "opening" });
      if (!opened) return;
      if (typeof opened.session_id !== "string" || !opened.session_id.startsWith("browser-")) {
        throw new CanvasWorkspaceError("Browser session identity is invalid");
      }
      state.browser.sessionId = opened.session_id;
      browserTools = browserToolsDraft();
      browserTools.artifacts = hasSelectedArtifact ? selectedArtifactId : "";
      state.browser.nodeId = node.node_id;
      state.browser.policy = policy;
      const navigated = await browserCall({
        action: "navigate",
        session_id: opened.session_id,
        url: node.reference_id,
        navigation_policy: policy,
        confirm_private: confirmPrivate,
        timeout_seconds: 20
      }, { status: "navigating" });
      if (!navigated) {
        const failure = state.browser.error;
        await closeBrowserSession();
        if (failure && state.mounted) { state.browser.error = failure; draw(); }
        return;
      }
      state.browser.url = navigated.url;
      state.browser.title = navigated.title;
      browserTools.recipeTitle = navigated.title || "Web recipe";
      try { browserTools.recipeOrigin = new URL(navigated.url).origin; } catch (_ignored) {}
      await browserSnapshot();
      if (state.browser.status === "ready") await browserScreenshot();
    }

    async function checkBrowserAvailability() {
      if (state.browserAvailabilityLoading || state.suspended || !state.mounted) return;
      state.browserAvailabilityLoading = true;
      try {
        const [result, presets] = await Promise.all([deps.applicationClient.invoke("/browser/actions", {
          method: "POST", body: { action: "status" }, timeoutMs: 15000,
          signal: activationController.signal
        }), deps.applicationClient.invoke("/browser/actions", {
          method: "POST", body: { action: "devices" }, timeoutMs: 15000,
          signal: activationController.signal
        })]);
        if (state.mounted && !state.suspended) {
          state.browserAvailability = result;
          state.browserDevices = Array.isArray(presets.devices) ? presets.devices : [];
        }
      } catch (error) {
        if (state.mounted && error?.name !== "AbortError") state.browserAvailability = {
          available: false, reason: safeError(error)
        };
      } finally {
        state.browserAvailabilityLoading = false;
        if (state.mounted && !state.suspended) draw();
      }
    }

    async function browserInteract(ref, interaction, argument) {
      if (state.browser.sessionId === null) return;
      if (!window.confirm(`Run ${interaction} on the exact current-page reference ${ref}?`)) return;
      const body = {
        action: "interact",
        session_id: state.browser.sessionId,
        ref,
        interaction,
        confirm: true,
        timeout_seconds: 20
      };
      const argumentName = { fill: "text", select_option: "option", press: "key" }[interaction];
      if (argumentName) body[argumentName] = argument;
      const result = await browserCall(body, { status: "interacting" });
      if (!result) return;
      state.browser.url = result.url;
      state.browser.title = result.title;
      state.browser.snapshot = null;
      await browserSnapshot();
      if (state.browser.status === "ready") await browserScreenshot();
    }

    async function browserScreenshot() {
      if (state.browser.sessionId === null) return;
      const result = await browserCall({
        action: "screenshot",
        session_id: state.browser.sessionId,
        full_page: false,
        timeout_seconds: 20
      }, { status: "capturing" });
      if (!result) return;
      const artifactId = result.artifact?.artifact_id;
      if (result.schema_version !== 1 || !ARTIFACT_ID.test(artifactId) || result.content_exposed_as_path !== false) {
        throw new CanvasWorkspaceError("Browser screenshot artifact response is invalid");
      }
      state.browser.screenshotArtifactId = artifactId;
      state.browser.status = "ready";
      draw();
    }

    async function runBrowserTool(body, label) {
      if (body.action === "research") {
        if (!["idle", "ready", "error"].includes(state.browser.status)) return;
        browserTools.researchResult = null;
        const result = await browserCall(body, { status: "researching" });
        if (!result) return;
        browserTools.researchResult = result;
        state.browser.status = state.browser.sessionId ? "ready" : "idle";
        draw();
        return;
      }
      if (!state.browser.sessionId || !["ready", "error"].includes(state.browser.status)) return;
      if (["vision.describe", "vision.locate", "vision.click"].includes(body.action)) browserTools.visionResult = null;
        const savedRead = ["snapshot.load", "snapshot.list", "plan.compile", "plan.preview", "manifest.compile", "manifest.preview", "vision.routes"].includes(body.action);
      const result = await browserCall(body.action.startsWith("recipe.") || savedRead ? body : { ...body, session_id: state.browser.sessionId, timeout_seconds: 20 });
        if (!result) return;
        if (body.action === "vision.routes") {
          browserTools.visionRoutes = result.routes;
          if (!result.routes.some(route => route.route_ref === browserTools.visionRoute)) browserTools.visionRoute = "";
        }
        if (["vision.describe", "vision.locate"].includes(body.action)) {
          browserTools.visionResult = result;
          if (ARTIFACT_ID.test(result.artifact_id || "")) state.browser.screenshotArtifactId = result.artifact_id;
        }
        if (body.action === "vision.click") browserTools.visionResult = null;
      browserTools.result = ["journal", "layout.inspect"].includes(body.action) ? result : null;
      browserTools.notice = `${label} completed.`;
      if (["plan.compile", "plan.preview", "manifest.compile", "manifest.preview"].includes(body.action)) browserTools.planResult = result;
      if (body.action === "snapshot.list") browserTools.snapshotPage = result;
      if (body.action === "snapshot.load" || body.action === "snapshot.save") {
        browserTools.savedSnapshot = result.snapshot;
        browserTools.snapshotId = result.artifact_id || result.artifact?.artifact_id;
      }
      if (body.action === "recipe.list") browserTools.recipePage = result;
      if (body.action === "recipe.preview") browserTools.recipePreview = result;
      if (body.action === "recipe.get" || body.action === "recipe.derive") {
        browserTools.recipe = result.recipe;
        browserTools.recipeId = result.artifact_id || result.artifact?.artifact_id;
        browserTools.recipeOperation = result.recipe.operations[0]?.id || "";
        browserTools.recipeInputs = Object.create(null);
        browserTools.recipePreview = null;
      }
      if (body.action === "har.start") browserTools.notice = "HAR recording started. Save HAR when finished.";
      if (body.action === "trace.start") browserTools.notice = "Trace recording started. Save trace within 60 seconds; recording also stops at its size limit.";
      if (result.artifact) {
        const id = result.artifact.artifact_id;
        if (!ARTIFACT_ID.test(id) || result.content_exposed_as_path !== false) throw new CanvasWorkspaceError("Browser export response is invalid");
        const filename = result.filename || `browser.${body.action === "recipe.derive" ? "recipe.json" : body.action === "trace.export" ? "zip" : body.action === "har.export" ? "har" : body.format === "playwright_python" ? "py" : body.format === "playwright_js" ? "js" : "feature"}`;
        if (body.action === "har.export") browserTools.harId = id;
        browserTools.exports = [{ id, label: result.filename || label, filename }, ...browserTools.exports.filter(saved => saved.id !== id)].slice(0, 8);
        browserTools.notice = "Saved to artifacts. Download the file or add it to Canvas below.";
      }
      state.browser.status = "ready";
      if (result.refs_invalidated || body.action === "upload") {
        state.browser.snapshot = null;
        browserTools.ref = "";
        await browserSnapshot();
        if (state.browser.status === "ready") await browserScreenshot();
      } else draw();
    }

    async function previewArtifact(node) {
      if (node.node_kind !== "artifact" || state.suspended) return;
      const cached = artifactMetaCache.get(node.reference_id);
      if (cached && cached.detail && (!isTextReadableArtifact(cached.detail.manifest?.media_type, node.label) || cached.text !== null)) {
        state.artifact = { id: node.reference_id, status: "ready", detail: cached.detail, text: cached.text, truncated: cached.truncated, error: null };
        draw();
        return;
      }
      resetArtifactPreview();
      artifactController = new AbortController();
      const selectedController = artifactController;
      state.artifact = { id: node.reference_id, status: "loading", detail: null, text: null, truncated: false, error: null };
      draw();
      try {
        const detail = await deps.artifactClient.readDetail(node.reference_id, { signal: selectedController.signal });
        if (!state.mounted || state.suspended || selectedController !== artifactController) return;
        state.artifact.detail = detail;
        if (isTextReadableArtifact(detail.manifest.media_type, node.label)) {
          const result = await deps.artifactClient.readTextPreview(node.reference_id, {
            sizeBytes: detail.manifest.size_bytes,
            signal: selectedController.signal
          });
          if (!state.mounted || state.suspended || selectedController !== artifactController) return;
          state.artifact.text = result.text;
          state.artifact.truncated = result.truncated;
        }
        state.artifact.status = "ready";
        if (artifactMetaCache.size >= 48) artifactMetaCache.delete(artifactMetaCache.keys().next().value);
        artifactMetaCache.set(node.reference_id, {
          detail: state.artifact.detail,
          text: state.artifact.text,
          truncated: state.artifact.truncated
        });
      } catch (error) {
        if (!state.mounted || error?.name === "AbortError" || selectedController !== artifactController) return;
        state.artifact.status = "error";
        state.artifact.error = error;
        report("Canvas artifact preview", error);
      } finally {
        if (selectedController === artifactController) draw();
      }
    }

    function prefetchArtifactCard(node) {
      const id = node.reference_id;
      if (!id || artifactMetaCache.has(id) || artifactMetaInflight.has(id) || state.suspended || !state.mounted) return;
      if (artifactMetaInflight.size >= 4) return;
      artifactMetaInflight.add(id);
      deps.artifactClient.readDetail(id, { signal: activationController.signal }).then(async (detail) => {
        let text = null;
        let truncated = false;
        if (isTextReadableArtifact(detail.manifest.media_type, node.label) && detail.manifest.size_bytes <= 256 * 1024) {
          try {
            const res = await deps.artifactClient.readTextPreview(id, { sizeBytes: detail.manifest.size_bytes, signal: activationController.signal });
            text = res.text;
            truncated = res.truncated;
          } catch { /* metadata alone is still useful for the board card */ }
        }
        if (artifactMetaCache.size >= 48) artifactMetaCache.delete(artifactMetaCache.keys().next().value);
        artifactMetaCache.set(id, { detail, text, truncated });
        if (state.mounted && !state.suspended) draw();
      }).catch(() => {
        /* Card falls back cleanly when metadata is unavailable. */
      }).finally(() => {
        artifactMetaInflight.delete(id);
      });
    }

    function openExpandDialog(title, buildContent) {
      const dialog = element("dialog", "canvas-expand-dialog");
      const head = element("header", "canvas-expand-head");
      const titleEl = element("strong", "", title);
      const titleId = deps.makeIdentity("canvas-expand-title");
      titleEl.id = titleId;
      dialog.setAttribute("aria-labelledby", titleId);
      head.append(titleEl);
      const closeBtn = button("Close", "button secondary");
      closeBtn.addEventListener("click", () => dialog.close());
      head.append(closeBtn);
      const body = element("div", "canvas-expand-body");
      body.append(buildContent());
      dialog.append(head, body);
      dialog.addEventListener("close", () => dialog.remove());
      dialog.addEventListener("click", (event) => {
        if (event.target === dialog) dialog.close();
      });
      document.body.append(dialog);
      if (typeof dialog.showModal === "function") dialog.showModal();
      else dialog.setAttribute("open", "");
      cleanups.add(() => { if (dialog.isConnected) dialog.remove(); });
    }

    function renderNodeBody(node, compact = false) {
      const body = element("div", "canvas-workspace-node-body");
      if (node.node_kind === "note") {
        if (node.annotation) body.append(renderMarkdown(node.annotation, { compact }));
        else body.append(element("p", "canvas-note-empty", "Empty note"));
      } else if (node.node_kind === "url") {
        const info = classifyUrl(node.reference_id);
        const media = renderDirectUrlMedia(node.reference_id, {
          title: nodeTitle(node),
          compact,
          cleanups,
          onExpand: compact ? null : () => openExpandDialog(nodeTitle(node), () => renderDirectUrlMedia(node.reference_id, { title: nodeTitle(node), tall: true, cleanups }) || element("p", "", node.reference_id))
        });
        if (media) {
          body.append(media);
          const caption = element("small", "canvas-reference-host", info.host);
          body.append(caption);
        } else {
          const validHref = info.href || safeHref(node.reference_id);
          const urlCard = element("div", "canvas-url-card");
          urlCard.append(element("strong", "canvas-reference-host", info.host || node.reference_id));
          if (validHref) {
            try {
              const parsed = new URL(validHref);
              const path = `${parsed.pathname}${parsed.search}`;
              if (path && path !== "/") urlCard.append(element("small", "canvas-url-path", path));
            } catch { /* ignore */ }
          }
          body.append(urlCard);
          if (!compact && validHref) {
            const link = element("a", "button secondary canvas-external-link", "Open in system browser");
            link.href = validHref;
            link.target = "_blank";
            link.rel = "noopener noreferrer";
            body.append(link);
          }
        }
      } else if (compact && node.node_kind === "artifact") {
        const cached = artifactMetaCache.get(node.reference_id);
        if (node.provenance_labels?.includes("web-preview")) {
          body.append(element("p", "canvas-card-hint", "Interactive app bundle · Select to launch live preview."));
        } else if (!cached) {
          queueMicrotask(() => prefetchArtifactCard(node));
          body.append(element("p", "canvas-card-hint", "Loading preview…"));
        } else {
          const manifest = cached.detail.manifest;
          const kind = classifyArtifact(manifest.media_type, node.label, cached.text);
          const contentUrl = deps.artifactClient.nativeContentPath(node.reference_id);
          if (kind === "image" || kind === "svg") {
            const stage = element("div", "canvas-media-stage is-card");
            const img = element("img", "canvas-artifact-image is-card-thumb");
            img.alt = nodeTitle(node);
            img.loading = "lazy";
            img.src = contentUrl;
            stage.append(img);
            body.append(stage);
          } else if (kind === "video") {
            const stage = element("div", "canvas-media-stage is-video is-card");
            const vid = element("video", "canvas-artifact-media is-card-thumb");
            vid.muted = true;
            vid.preload = "metadata";
            vid.playsInline = true;
            vid.src = contentUrl;
            stage.append(vid);
            body.append(stage);
          } else if (kind === "audio") {
            body.append(element("p", "canvas-card-hint", `Audio · ${formatBytes(manifest.size_bytes)} · Select to play`));
          } else if (kind === "pdf") {
            body.append(element("p", "canvas-card-hint", `PDF Document · ${formatBytes(manifest.size_bytes)} · Select to view`));
          } else if (kind === "html") {
            body.append(element("p", "canvas-card-hint", `HTML page · ${formatBytes(manifest.size_bytes)} · Select for a static preview`));
          } else if (kind === "markdown" && cached.text) {
            body.append(renderMarkdown(cached.text.slice(0, 900), { compact: true }));
          } else if (cached.text) {
            body.append(element("pre", "canvas-card-snippet", cached.text.slice(0, 500)));
          } else {
            body.append(element("p", "canvas-card-hint", `${manifest.media_type} · ${formatBytes(manifest.size_bytes)}`));
          }
        }
      } else {
        body.append(
          element("code", "canvas-reference-id", node.reference_id),
          node.reference_revision ? element("small", "", `Revision ${node.reference_revision}`) : element("span")
        );
      }
      if (node.annotation && node.node_kind !== "note" && !(node.provenance_labels?.includes("web-preview") && node.annotation === "Contained preview of selected immutable workspace files.")) {
        body.append(element("p", "canvas-node-annotation", node.annotation));
      }
      return body;
    }

    function renderArtifactPreview(node) {
      const panel = element("section", "canvas-artifact-preview");
      if (state.artifact.id !== node.reference_id || state.artifact.status === "idle") {
        queueMicrotask(() => {
          if (state.mounted && !state.suspended && state.selectedNodeId === node.node_id) previewArtifact(node);
        });
        panel.setAttribute("aria-busy", "true");
        panel.append(element("p", "canvas-notice", "Loading preview…"));
        return panel;
      }
      if (state.artifact.status === "loading") {
        panel.setAttribute("aria-busy", "true");
        panel.append(element("p", "canvas-notice", "Loading preview…"));
        return panel;
      }
      if (state.artifact.status === "error") {
        panel.append(canvasError(state.artifact.error, true));
        return panel;
      }
      const manifest = state.artifact.detail.manifest;
      if (manifest.media_type === MANAGED_PREVIEW_MEDIA_TYPE) {
        return managedPreview.render(node, state.snapshot.canvas_id);
      }
      const contentUrl = deps.artifactClient.nativeContentPath(node.reference_id);
      panel.append(renderRichArtifact({
        node,
        manifest,
        text: state.artifact.text,
        truncated: state.artifact.truncated,
        contentUrl,
        title: nodeTitle(node),
        cleanups,
        onExpand: () => openExpandDialog(nodeTitle(node), () => renderRichArtifact({
          node,
          manifest,
          text: state.artifact.text,
          truncated: state.artifact.truncated,
          contentUrl,
          title: nodeTitle(node),
          tall: true,
          cleanups
        }))
      }));
      return panel;
    }

    function localMediaUrl(rawPath) {
      const base = localMediaDraft.baseUrl.trim().replace(/\/+$/, "");
      if (!rawPath) return "";
      if (/^https?:\/\//i.test(rawPath)) return rawPath;
      return `${base}${rawPath.startsWith("/") ? "" : "/"}${rawPath}`;
    }

    async function runLocalMediaFetch(mode = "library") {
      const base = localMediaDraft.baseUrl.trim().replace(/\/+$/, "");
      let parsed;
      try { parsed = new URL(base); } catch {
        localMediaDraft.error = "Enter a valid local media server URL (for example http://127.0.0.1:<port>).";
        draw();
        return;
      }
      if (!["127.0.0.1", "localhost", "[::1]"].includes(parsed.hostname)) {
        localMediaDraft.error = "Local media search only connects to loopback addresses (127.0.0.1 or localhost).";
        draw();
        return;
      }
      try {
        globalThis.sessionStorage?.setItem(LOCAL_MEDIA_BASE_URL_KEY, base);
      } catch { /* ignore storage errors */ }
      forgetLegacyLocalMediaToken();
      localMediaDraft.busy = true;
      localMediaDraft.error = null;
      localMediaDraft.notice = mode === "search" ? "Searching media providers…" : "Loading local media library…";
      draw();
      try {
        const body = mode === "search"
          ? {
              action: "local_media.search",
              base_url: base,
              token: localMediaDraft.token.trim(),
              query: localMediaDraft.query.trim(),
              kind: localMediaDraft.kind,
              sources: { pixabay: 2, pexels: 2, unsplash: 2 }
            }
          : {
              action: "local_media.library",
              base_url: base,
              token: localMediaDraft.token.trim(),
              per_page: 12
            };
        if (mode === "search" && !body.query) throw new Error("Enter a search term first.");
        const data = await deps.applicationClient.invoke("/canvases/actions", {
          method: "POST",
          body,
          timeoutMs: 35_000,
          signal: activationController.signal
        });
        const rawItems = Array.isArray(data?.items) ? data.items : [];
        localMediaDraft.items = rawItems.slice(0, 18).map((item, idx) => ({
          id: String(item.id || idx),
          title: item.title || `Media ${idx + 1}`,
          kind: item.kind || "photo",
          fileUrl: item.file_url || "",
          thumbUrl: item.thumb_url || item.file_url || "",
          source: item.source || "local"
        })).filter((item) => item.fileUrl);
        localMediaDraft.notice = localMediaDraft.items.length
          ? `Found ${localMediaDraft.items.length} media item(s). Click Pin to Canvas to import and display.`
          : "No media items returned.";
      } catch (error) {
        localMediaDraft.error = safeError(error);
        localMediaDraft.notice = null;
      } finally {
        localMediaDraft.busy = false;
        if (state.mounted) draw();
      }
    }

    function renderLocalMediaPanel() {
      const panel = element("details", "canvas-companion-add canvas-local-media-panel");
      panel.open = localMediaDraft.open;
      panel.addEventListener("toggle", () => { if (panel.isConnected) localMediaDraft.open = panel.open; });
      panel.append(element("summary", "", "Local media search (photos & videos)"));
      const form = element("div", "canvas-companion-form");
      const baseInput = input(localMediaDraft.baseUrl, { maxLength: 256 });
      baseInput.placeholder = "http://127.0.0.1:<port>";
      baseInput.addEventListener("input", () => { localMediaDraft.baseUrl = baseInput.value; });
      const tokenInput = input(localMediaDraft.token, { type: "password", maxLength: 256 });
      tokenInput.placeholder = "Bearer API token";
      tokenInput.addEventListener("input", () => { localMediaDraft.token = tokenInput.value; });
      const queryInput = input(localMediaDraft.query, { maxLength: 200 });
      queryInput.placeholder = "e.g. manta ray, aurora, mountain";
      queryInput.addEventListener("input", () => { localMediaDraft.query = queryInput.value; });
      const kindSelect = element("select", "canvas-input");
      for (const [val, lbl] of [["photo", "Photos"], ["video", "Videos"]]) {
        const opt = element("option", "", lbl); opt.value = val; kindSelect.append(opt);
      }
      kindSelect.value = localMediaDraft.kind;
      kindSelect.addEventListener("change", () => { localMediaDraft.kind = kindSelect.value; });
      const actions = element("div", "canvas-editor-actions");
      const searchBtn = button("Search media", "button primary");
      searchBtn.disabled = localMediaDraft.busy || state.busy;
      searchBtn.addEventListener("click", () => runLocalMediaFetch("search"));
      const browseBtn = button("Browse library", "button secondary");
      browseBtn.disabled = localMediaDraft.busy || state.busy;
      browseBtn.addEventListener("click", () => runLocalMediaFetch("library"));
      const forgetBtn = button("Forget token", "button quiet");
      forgetBtn.disabled = !localMediaDraft.token;
      forgetBtn.addEventListener("click", () => { clearLocalMediaToken(); draw(); });
      actions.append(searchBtn, browseBtn, forgetBtn);
      form.append(
        field("Local API endpoint", baseInput),
        field("API token", tokenInput, "Kept in memory for this page only; never saved."),
        field("Search query", queryInput),
        field("Media kind", kindSelect),
        actions
      );
      if (localMediaDraft.notice) form.append(element("p", "canvas-notice", localMediaDraft.notice));
      if (localMediaDraft.error) form.append(element("p", "inline-error", localMediaDraft.error));
      if (localMediaDraft.items.length) {
        const grid = element("div", "canvas-local-media-grid");
        for (const item of localMediaDraft.items) {
          const tile = element("div", "canvas-local-media-tile");
          const makeThumbFallback = () =>
            element("div", "canvas-local-media-thumb canvas-local-media-placeholder", `${item.kind === "video" ? "Video" : "Photo"} · Pin to preview`);
          if (item.kind === "video" && /\.(mp4|webm|mov)$/i.test(item.thumbUrl) && isSameOriginOrLocalMediaUrl(item.thumbUrl)) {
            const vid = element("video", "canvas-local-media-thumb");
            vid.muted = true; vid.preload = "metadata"; vid.src = item.thumbUrl;
            vid.addEventListener("error", () => { vid.replaceWith(makeThumbFallback()); }, { once: true });
            tile.append(vid);
          } else if (isSameOriginOrLocalMediaUrl(item.thumbUrl, { allowData: true })) {
            const img = element("img", "canvas-local-media-thumb");
            img.src = item.thumbUrl; img.alt = item.title; img.loading = "lazy";
            img.addEventListener("error", () => { img.replaceWith(makeThumbFallback()); }, { once: true });
            tile.append(img);
          } else {
            tile.append(makeThumbFallback());
          }
          tile.append(element("small", "canvas-local-media-caption", `${item.source} · ${item.title}`));
          const pin = button("Pin to Canvas", "button secondary canvas-mini-btn");
          pin.disabled = state.busy || localMediaDraft.busy || state.snapshot?.lifecycle !== "active";
          pin.addEventListener("click", async () => {
            if (localMediaDraft.busy || state.busy) return;
            localMediaDraft.busy = true;
            localMediaDraft.error = null;
            localMediaDraft.notice = `Importing ${item.title} into Canvas…`;
            draw();
            try {
              const captured = await deps.applicationClient.invoke("/canvases/actions", {
                method: "POST",
                body: { action: "local_media.pin", url: item.fileUrl, token: localMediaDraft.token.trim(), title: item.title },
                timeoutMs: 35_000,
                signal: activationController.signal
              });
              const count = state.snapshot.nodes.length;
              const col = count % 3;
              const row = Math.floor(count / 3);
              const node = makeCanvasNode({
                nodeId: deps.makeIdentity("node"),
                kind: "artifact",
                referenceId: captured.artifact_id,
                label: item.title.slice(0, 90),
                annotation: `Imported from ${item.source} (${item.kind})`,
                x: 32 + col * 388,
                y: 32 + row * 308,
                width: 360,
                height: 280,
                zIndex: count,
                provenanceLabels: ["local-media", item.kind]
              });
              localMediaDraft.busy = false;
              localMediaDraft.notice = `Pinned ${item.title} to Canvas.`;
              pendingNodeId = node.node_id;
              mutate({ upsertNodes: [node] }, "Media pinned to Canvas.");
            } catch (error) {
              localMediaDraft.busy = false;
              localMediaDraft.error = safeError(error);
              localMediaDraft.notice = null;
              if (state.mounted) draw();
            }
          });
          tile.append(pin);
          grid.append(tile);
        }
        form.append(grid);
      }
      panel.append(form);
      return panel;
    }

    function renderBrowserPanel(node) {
      const panel = element("section", "canvas-browser-panel");
      if (state.browserAvailability === null && !state.browserAvailabilityLoading) queueMicrotask(checkBrowserAvailability);
      const liveBar = element("div", "canvas-live-browser-bar");
      const liveInfo = element("div", "canvas-live-browser-copy");
      liveInfo.append(
        element("strong", "", "Interactive Live Browser"),
        element("small", "canvas-editor-hint", "Real Microsoft Edge WebView2 window — browse any webpage normally without headless/bot restrictions.")
      );
      const liveActions = element("div", "canvas-editor-actions");
      const openLive = button(liveBrowserState.open ? "Navigate Live Browser" : "Open Live Browser", "button primary");
      openLive.disabled = liveBrowserState.busy || state.suspended;
      openLive.addEventListener("click", () => openLiveBrowser(node.reference_id));
      liveActions.append(openLive);
      if (liveBrowserState.open) {
        const capLive = button("Pin screenshot", "button secondary");
        capLive.disabled = liveBrowserState.busy || state.busy || state.snapshot?.lifecycle !== "active";
        capLive.addEventListener("click", () => captureLiveBrowserToCanvas(node));
        const closeLive = button("Close", "button quiet");
        closeLive.disabled = liveBrowserState.busy;
        closeLive.addEventListener("click", () => closeLiveBrowser());
        liveActions.append(capLive, closeLive);
      }
      liveBar.append(liveInfo, liveActions);
      if (liveBrowserState.notice) liveBar.append(element("p", "canvas-notice", liveBrowserState.notice));
      if (liveBrowserState.error) liveBar.append(element("p", "inline-error", liveBrowserState.error));
      panel.append(liveBar);
      const head = element("div", "canvas-browser-head");
      head.append(element("h3", "", "Agent Headless Browser"));
      let viewportSettings = null;
      if (state.browser.sessionId === null) {
        const policy = element("select", "canvas-input canvas-browser-policy");
        const privateOriginCount = state.browserAvailability?.private_origins_configured || 0;
        for (const [value, label] of [["public", "Public network"], ["private_exact", "Configured private origin"]]) {
          const option = element("option", "", label);
          option.value = value;
          if (value === "private_exact") option.disabled = privateOriginCount === 0;
          policy.append(option);
        }
        policy.setAttribute("aria-label", "Browser navigation policy");
        const confirmPrivate = input("", { type: "checkbox" });
        const confirmation = field("Allow this private site", confirmPrivate, "The exact origin must be in AR_BROWSER_PRIVATE_ORIGINS when Rocko starts.");
        confirmation.hidden = true;
        policy.addEventListener("change", () => { confirmation.hidden = policy.value !== "private_exact"; });
        const open = button("Open browser", "button primary");
        open.disabled = !["idle", "ready", "error"].includes(state.browser.status) || state.suspended || state.browserAvailability?.available !== true;
        open.addEventListener("click", () => openBrowser(node, policy.value, confirmPrivate.checked).catch((error) => {
          state.browser.status = "error";
          state.browser.error = safeError(error);
          report("Canvas browser session", error);
          draw();
        }));
        head.append(policy, confirmation, open);
        viewportSettings = element("details", "canvas-browser-viewport-settings");
        const summary = element("summary", "", `Page size · ${state.browserViewportWidth} × ${state.browserViewportHeight}`);
        const dimensions = element("div", "canvas-geometry-grid");
        const device = element("select", "canvas-input");
        for (const name of ["", ...state.browserDevices]) {
          const option = element("option", "", name || "Custom page size"); option.value = name; device.append(option);
        }
        device.value = state.browserDevice;
        device.addEventListener("change", () => {
          state.browserDevice = device.value;
          dimensions.hidden = Boolean(device.value);
          summary.textContent = device.value || `Page size · ${state.browserViewportWidth} × ${state.browserViewportHeight}`;
        });
        dimensions.hidden = Boolean(state.browserDevice);
        if (state.browserDevice) summary.textContent = state.browserDevice;
        for (const [key, label, minimum, maximum] of [
          ["browserViewportWidth", "Width (px)", 320, 1920],
          ["browserViewportHeight", "Height (px)", 240, 1080]
        ]) {
          const control = input(state[key], { type: "number", min: minimum, max: maximum, step: 1 });
          control.addEventListener("input", () => {
            state[key] = control.value;
            summary.textContent = `Page size · ${state.browserViewportWidth} × ${state.browserViewportHeight}`;
          });
          dimensions.append(field(label, control));
        }
        viewportSettings.append(summary, field("Device", device), dimensions, element("small", "canvas-browser-policy-help", "Use a narrower width for a readable side preview."));
        if (state.browserAvailability?.available === true && privateOriginCount === 0) {
          head.append(element("small", "canvas-browser-policy-help", "Private sites: set AR_BROWSER_PRIVATE_ORIGINS before launch."));
        }
      } else {
        const snapshot = button("Update view");
        snapshot.disabled = !["ready", "error"].includes(state.browser.status);
        snapshot.addEventListener("click", () => browserSnapshot().then(() => {
          if (state.browser.status === "ready") return browserScreenshot();
        }).catch((error) => {
          state.browser.status = "error"; state.browser.error = safeError(error); report("Canvas browser snapshot", error); draw();
        }));
        const capture = button("Screenshot");
        capture.disabled = state.browser.status !== "ready";
        capture.addEventListener("click", () => browserScreenshot().catch((error) => {
          state.browser.status = "error"; state.browser.error = safeError(error); report("Canvas browser screenshot", error); draw();
        }));
        const close = button("Close browser", "button secondary");
        close.disabled = state.browser.status === "closing";
        close.addEventListener("click", () => closeBrowserSession());
        head.append(snapshot, capture, close);
      }
      panel.append(head);
      if (viewportSettings) panel.append(viewportSettings);
      if (state.browserAvailability === null) panel.append(element("p", "canvas-notice", "Checking browser availability..."));
      else if (state.browserAvailability.available !== true) {
        const unavailable = element("section", "canvas-browser-unavailable");
        const reason = state.browserAvailability.reason || state.browserAvailability.backends?.map((backend) => backend.reason).join(". ") || "The browser runtime is not ready.";
        unavailable.append(element("h4", "", "Browser unavailable"), element("p", "canvas-notice", "Open Browser setup to check the optional package and its requirements."));
        const explanation = element("details");
        explanation.append(element("summary", "", "Details"), element("p", "canvas-notice", reason));
        unavailable.append(explanation);
        const retry = button("Check again");
        retry.addEventListener("click", checkBrowserAvailability);
        unavailable.append(retry);
        if (typeof deps.openBrowserSetup === "function") {
          const setup = button("Browser setup");
          setup.addEventListener("click", deps.openBrowserSetup);
          unavailable.append(setup);
        }
        panel.append(unavailable);
      }
      panel.append(element("p", "canvas-notice", "View the page and use Page controls to interact. The preview refreshes after each action."));
      if (["opening", "navigating", "snapshotting", "interacting", "capturing", "closing", "working"].includes(state.browser.status)) {
        panel.setAttribute("aria-busy", "true");
        const status = element("p", "canvas-notice canvas-browser-progress", `${human(state.browser.status)}...`);
        status.setAttribute("role", "status");
        status.prepend(element("span", "activity-indicator"));
        panel.append(status);
      }
      if (state.browser.error) panel.append(element("p", "inline-error", state.browser.error));
      panel.append(renderBrowserResearch({
        draft: browserTools,
        ready: state.browserAvailability?.available === true && ["idle", "ready", "error"].includes(state.browser.status),
        busy: state.browser.status === "researching", run: runBrowserTool,
        cancel: () => {
          browserController?.abort(); browserController = null;
          state.browser.status = state.browser.sessionId ? "ready" : "idle";
          state.browser.error = "Research cancelled; temporary sessions are closing."; draw();
        },
        onError: error => { state.browser.error = safeError(error); draw(); }
      }));
      if (state.browser.sessionId !== null) {
        const facts = element("dl", "canvas-facts");
        for (const [label, value] of [
          ["Session", state.browser.sessionId],
          ["Policy", state.browser.policy || "Not available"],
          ["Title", state.browser.title || "Not available"],
          ["URL", state.browser.url || node.reference_id]
        ]) facts.append(element("dt", "", label), element("dd", "", value));
        const details = element("details", "canvas-browser-session-details");
        details.append(element("summary", "", state.browser.title || "Session details"), facts);
        panel.append(details);
        panel.append(renderBrowserTools({
          draft: browserTools, ready: ["ready", "error"].includes(state.browser.status), snapshot: state.browser.snapshot,
          run: runBrowserTool, artifactPath: id => deps.artifactClient.nativeContentPath(id),
          redraw: draw,
          canSave: !state.busy && state.snapshot.lifecycle === "active",
          onError: error => { state.browser.status = "error"; state.browser.error = safeError(error); report("Canvas browser tools", error); draw(); },
          onSave: saved => {
            const added = makeCanvasNode({ nodeId: deps.makeIdentity("node"), kind: "artifact", referenceId: saved.id,
              label: saved.label, x: node.x + 36, y: node.y + node.height + 36, zIndex: state.snapshot.nodes.length });
            mutate({ upsertNodes: [added] }, "Browser artifact added to Canvas.");
            state.selectedNodeId = added.node_id;
          }
        }));
      }
      if (state.browser.snapshot) {
        if (state.browser.snapshot.truncated) panel.append(element("p", "canvas-notice warning", "The semantic page state reached its 120-node or 16 KiB text bound."));
        const list = element("ol", "canvas-browser-node-list");
        for (const item of state.browser.snapshot.nodes) {
          const row = element("li", "canvas-browser-node-row");
          const copy = element("div");
          copy.append(element("span", "canvas-node-kind", `${item.role || item.kind || "node"} · ${item.ref}`), element("strong", "", item.name || "Unnamed page element"));
          row.append(copy);
          if (item.kind === "interactive") {
            const controls = element("div", "canvas-browser-actions");
            const action = element("select", "canvas-input");
            action.setAttribute("aria-label", `Action for browser reference ${item.ref}`);
            for (const value of ["click", "fill", "select_option", "check", "uncheck", "hover", "press"]) {
              const option = element("option", "", human(value)); option.value = value; action.append(option);
            }
            const argument = input("", { maxLength: 4096 });
            argument.placeholder = "Text, option, or key when required";
            argument.setAttribute("aria-label", `Argument for browser reference ${item.ref}`);
            const run = button("Run", "button secondary");
            run.disabled = state.browser.status !== "ready" || item.disabled === true;
            run.addEventListener("click", () => browserInteract(item.ref, action.value, argument.value).catch((error) => {
              state.browser.status = "error"; state.browser.error = safeError(error); report("Canvas browser interaction", error); draw();
            }));
            controls.append(action, argument, run);
            row.append(controls);
          }
          list.append(row);
        }
        const controls = element("details", "canvas-browser-page-controls");
        controls.open = browserDetailsOpen;
        controls.addEventListener("toggle", () => { browserDetailsOpen = controls.open; });
        controls.append(element("summary", "", `Page controls (${state.browser.snapshot.node_count})`), list);
        panel.append(controls);
      }
      if (state.browser.screenshotArtifactId) {
        const frame = element("div", "canvas-browser-screenshot");
        const viewport = element("div", "canvas-browser-image-viewport");
        const image = element("img");
        image.alt = `Screenshot of ${state.browser.title || node.reference_id}`;
        image.src = deps.artifactClient.nativeContentPath(state.browser.screenshotArtifactId);
        viewport.append(image);
        const add = button("Save to Canvas", "button secondary");
        add.disabled = state.busy || state.snapshot.lifecycle !== "active";
        add.addEventListener("click", () => {
          const screenshotNode = makeCanvasNode({
            nodeId: deps.makeIdentity("node"),
            kind: "artifact",
            referenceId: state.browser.screenshotArtifactId,
            label: state.browser.title ? `${state.browser.title} screenshot` : "Browser screenshot",
            annotation: `Captured from ${state.browser.url || node.reference_id}`,
            x: node.x + 36,
            y: node.y + node.height + 36,
            width: 480,
            height: 300,
            zIndex: state.snapshot.nodes.length
          });
          mutate({ upsertNodes: [screenshotNode] }, "Browser screenshot artifact added to Canvas.");
          state.selectedNodeId = screenshotNode.node_id;
        });
        frame.append(viewport, add);
        panel.append(frame);
      }
      return panel;
    }

    function renderCompanion() {
      const shell = element("section", "canvas-companion");
      const toolbar = element("div", "canvas-companion-toolbar");
      const picker = element("select", "canvas-input");
      picker.setAttribute("aria-label", "Canvas item");
      if (!state.selectedNodeId && state.snapshot.nodes.length) state.selectedNodeId = state.snapshot.nodes.at(-1).node_id;
      for (const node of state.snapshot.nodes) {
        const option = element("option", "", nodeTitle(node));
        option.value = node.node_id;
        picker.append(option);
      }
      if (!state.snapshot.nodes.length) {
        const placeholder = element("option", "", "No items yet");
        placeholder.value = "";
        picker.append(placeholder);
      }
      picker.value = state.selectedNodeId || "";
      picker.disabled = !state.snapshot.nodes.length;
      picker.addEventListener("change", () => {
        closeBrowserSession({ redraw: false }).then(() => { if (state.mounted) draw(); });
        state.selectedNodeId = picker.value;
        resetArtifactPreview();
        draw();
      });
      const refreshButton = button("Refresh");
      refreshButton.disabled = state.busy;
      refreshButton.addEventListener("click", refresh);
      toolbar.append(picker, refreshButton);
      const status = element("p", "canvas-companion-sync", syncError || `Live updates · Revision ${state.snapshot.revision}`);
      status.setAttribute("role", "status");
      shell.append(toolbar, status);
      if (state.notice) shell.append(element("p", "canvas-notice", state.notice));
      if (state.error) shell.append(canvasError(state.error));
      if (state.snapshot.lifecycle !== "active") shell.append(element("p", "canvas-notice", "This Canvas is read-only. Open the full workspace to manage it."));
      const selected = state.snapshot.nodes.find((node) => node.node_id === state.selectedNodeId);
      if (selected) {
        const preview = element("section", "canvas-companion-preview");
        preview.append(element("h3", "", nodeTitle(selected)));
        if (selected.node_kind === "artifact") {
          preview.append(renderArtifactPreview(selected));
          if (state.artifact.id !== selected.reference_id) {
            queueMicrotask(() => {
              if (state.mounted && !state.suspended && state.selectedNodeId === selected.node_id) previewArtifact(selected);
            });
          }
        } else if (selected.node_kind === "url") {
          const direct = renderDirectUrlMedia(selected.reference_id, {
            title: nodeTitle(selected),
            cleanups,
            onExpand: () => openExpandDialog(nodeTitle(selected), () => renderDirectUrlMedia(selected.reference_id, { title: nodeTitle(selected), tall: true, cleanups }) || element("p", "", selected.reference_id))
          });
          if (direct) preview.append(direct);
          preview.append(renderBrowserPanel(selected));
        } else preview.append(renderNodeBody(selected));
        shell.append(preview);
      } else {
        const empty = element("div", "canvas-companion-empty");
        empty.append(element("h3", "", "Room for your work"), element("p", "", "Canvas items appear here as they are saved. Add a page or note to get started."));
        shell.append(empty);
      }
      const add = element("details", "canvas-companion-add");
      add.open = companionDraft.open;
      add.append(element("summary", "", "Add page or note"));
      const form = element("form", "canvas-companion-form");
      const kind = element("select", "canvas-input");
      for (const [value, label] of [["url", "Web page"], ["note", "Note"]]) {
        const option = element("option", "", label); option.value = value; kind.append(option);
      }
      const label = input("", { maxLength: 120 });
      const content = element("textarea", "canvas-input");
      content.maxLength = 4096;
      content.required = true;
      const save = button("Add to Canvas", "button primary");
      kind.value = companionDraft.kind;
      label.value = companionDraft.title;
      content.value = companionDraft.content;
      kind.dataset.focusKey = "canvas.companion.kind";
      label.dataset.focusKey = "canvas.companion.title";
      content.dataset.focusKey = "canvas.companion.content";
      const remember = () => {
        companionDraft = { open: add.open, kind: kind.value, title: label.value, content: content.value };
      };
      for (const control of [kind, label, content]) control.addEventListener("input", remember);
      add.addEventListener("toggle", () => { if (add.isConnected) remember(); });
      save.type = "submit";
      save.disabled = state.busy || state.snapshot.lifecycle !== "active";
      form.append(field("Type", kind), field("Title", label), field("URL or note", content), save);
      form.addEventListener("submit", (event) => {
        event.preventDefault();
        try {
          const node = makeCanvasNode({
            nodeId: deps.makeIdentity("node"), kind: kind.value, label: label.value.trim(),
            referenceId: kind.value === "url" ? content.value.trim() : null,
            annotation: kind.value === "note" ? content.value : ""
          });
          pendingNodeId = node.node_id;
          mutate({ upsertNodes: [node] }, "Added to Canvas.");
        } catch (error) {
          let failure = form.querySelector(".inline-error");
          if (!failure) { failure = element("p", "inline-error"); form.append(failure); }
          failure.textContent = safeError(error);
        }
      });
      add.append(form);
      shell.append(add, renderLocalMediaPanel(), fileHandoffPanel());
      return shell;
    }

    function installResize(card, node) {
      if (state.snapshot.lifecycle !== "active") return;
      const handle = element("div", "canvas-resize-handle");
      handle.title = "Drag to resize card";
      handle.setAttribute("aria-hidden", "true");
      card.append(handle);
      handle.addEventListener("pointerdown", (event) => {
        if (event.button !== 0) return;
        event.preventDefault();
        event.stopPropagation();
        const zoom = state.snapshot.viewport.zoom;
        const start = { x: event.clientX, y: event.clientY, w: node.width, h: node.height };
        let nextW = node.width;
        let nextH = node.height;
        const onMove = (move) => {
          nextW = Math.round(clamp(start.w + (move.clientX - start.x) / zoom, 180, MAX_RENDER_SIZE));
          nextH = Math.round(clamp(start.h + (move.clientY - start.y) / zoom, 120, MAX_RENDER_SIZE));
          card.style.width = `${nextW}px`;
          card.style.height = `${nextH}px`;
        };
        const onUp = () => {
          window.removeEventListener("pointermove", onMove);
          window.removeEventListener("pointerup", onUp);
          if (nextW !== node.width || nextH !== node.height) {
            mutate({ upsertNodes: [{ ...node, width: nextW, height: nextH }] }, "Card resized.");
          }
        };
        window.addEventListener("pointermove", onMove);
        window.addEventListener("pointerup", onUp, { once: true });
        cleanups.add(() => {
          window.removeEventListener("pointermove", onMove);
          window.removeEventListener("pointerup", onUp);
        });
      });
    }

    function applyZoomStep(plane, world, factor) {
      if (state.busy || state.snapshot.lifecycle !== "active") return;
      const vp = state.snapshot.viewport;
      const nextZoom = Math.round(clamp(vp.zoom * factor, 0.2, 3) * 100) / 100;
      if (nextZoom === vp.zoom) return;
      const rect = plane.getBoundingClientRect();
      const cx = rect.width / 2;
      const cy = rect.height / 2;
      const ratio = nextZoom / vp.zoom;
      const nextX = Math.round((cx - (cx - vp.x) * ratio) * 100) / 100;
      const nextY = Math.round((cy - (cy - vp.y) * ratio) * 100) / 100;
      world.style.transform = `translate3d(${nextX}px, ${nextY}px, 0) scale(${nextZoom})`;
      mutate({ viewport: { x: nextX, y: nextY, zoom: nextZoom } }, `Zoom ${Math.round(nextZoom * 100)}%.`, { viewportAction: true });
    }

    function installDrag(card, node) {
      if (state.snapshot.lifecycle !== "active") return;
      const header = card.querySelector(".canvas-workspace-node-head");
      const onDown = (event) => {
        if (event.button !== 0 || event.target.closest("button,a,input,textarea,select")) return;
        event.preventDefault();
        state.selectedNodeId = node.node_id;
        const zoom = state.snapshot.viewport.zoom;
        const start = { x: event.clientX, y: event.clientY, nodeX: node.x, nodeY: node.y };
        let nextX = node.x;
        let nextY = node.y;
        const onMove = (move) => {
          nextX = Math.round((start.nodeX + (move.clientX - start.x) / zoom) * 100) / 100;
          nextY = Math.round((start.nodeY + (move.clientY - start.y) / zoom) * 100) / 100;
          const projected = projectCanvasNode({ ...node, x: nextX, y: nextY });
          card.style.left = `${projected.x}px`;
          card.style.top = `${projected.y}px`;
        };
        const onUp = () => {
          window.removeEventListener("pointermove", onMove);
          window.removeEventListener("pointerup", onUp);
          if (nextX !== node.x || nextY !== node.y) {
            mutate({ upsertNodes: [{ ...node, x: nextX, y: nextY }] }, "Node position saved.");
          } else draw();
        };
        window.addEventListener("pointermove", onMove);
        window.addEventListener("pointerup", onUp, { once: true });
        cleanups.add(() => {
          window.removeEventListener("pointermove", onMove);
          window.removeEventListener("pointerup", onUp);
        });
      };
      header.addEventListener("pointerdown", onDown);
    }

    function renderPlane() {
      const shell = element("section", "canvas-workspace-plane-shell");
      const toolbar = element("div", "canvas-plane-toolbar");
      const viewport = state.snapshot.viewport;
      const active = state.snapshot.lifecycle === "active";

      const quickGroup = element("div", "canvas-toolbar-group");
      const quickNote = button("+ Note", "button quiet canvas-toolbar-btn");
      quickNote.disabled = state.busy || !active;
      quickNote.addEventListener("click", () => { state.editor = "add"; state.addKind = "note"; draw(); });
      const quickUrl = button("+ Web / Media URL", "button quiet canvas-toolbar-btn");
      quickUrl.disabled = state.busy || !active;
      quickUrl.addEventListener("click", () => { state.editor = "add"; state.addKind = "url"; draw(); });
      const quickMedia = button("Media API", "button quiet canvas-toolbar-btn");
      quickMedia.disabled = state.busy || !active;
      quickMedia.addEventListener("click", () => { state.editor = "add"; state.addKind = "artifact"; localMediaDraft.open = true; draw(); });
      const quickLiveBrowser = button("Live Browser", "button quiet canvas-toolbar-btn");
      quickLiveBrowser.disabled = liveBrowserState.busy || state.suspended;
      quickLiveBrowser.title = "Open a real interactive Edge WebView2 browser window.";
      quickLiveBrowser.addEventListener("click", () => {
        const selected = state.snapshot.nodes.find((n) => n.node_id === state.selectedNodeId && n.node_kind === "url");
        openLiveBrowser(selected ? selected.reference_id : "https://en.wikipedia.org");
      });
      quickGroup.append(quickNote, quickUrl, quickMedia, quickLiveBrowser);

      const viewGroup = element("div", "canvas-toolbar-group");
      const plane = element("div", "canvas-workspace-plane");
      plane.tabIndex = 0;
      plane.setAttribute("aria-label", `${state.snapshot.name} visual workspace`);
      const world = element("div", "canvas-workspace-world");
      world.style.transform = `translate3d(${viewport.x}px, ${viewport.y}px, 0) scale(${viewport.zoom})`;

      const zoomOut = button("−", "button quiet canvas-toolbar-icon");
      zoomOut.setAttribute("aria-label", "Zoom out");
      zoomOut.disabled = state.busy || !active;
      zoomOut.addEventListener("click", () => applyZoomStep(plane, world, 0.8));
      const zoomChip = element("span", "canvas-zoom-chip", `${Math.round(viewport.zoom * 100)}%`);
      zoomChip.title = `x ${viewport.x} · y ${viewport.y}`;
      const zoomIn = button("+", "button quiet canvas-toolbar-icon");
      zoomIn.setAttribute("aria-label", "Zoom in");
      zoomIn.disabled = state.busy || !active;
      zoomIn.addEventListener("click", () => applyZoomStep(plane, world, 1.25));

      const tidy = button("Tidy", "button quiet canvas-toolbar-btn");
      tidy.disabled = state.busy || !active || state.snapshot.nodes.length < 2;
      tidy.title = "Arrange all Canvas items into a clean non-overlapping grid.";
      tidy.addEventListener("click", () => {
        const arranged = autoLayoutCanvasNodes(state.snapshot.nodes);
        const bounds = plane.getBoundingClientRect();
        const nextViewport = bounds.width >= 48 && bounds.height >= 48
          ? fitCanvasViewport(arranged, bounds.width, bounds.height)
          : { x: 24, y: 24, zoom: 1 };
        mutate({ upsertNodes: arranged, viewport: nextViewport }, "Canvas items neatly arranged.");
      });

      const fitContent = button("Fit", "button quiet canvas-toolbar-btn");
      fitContent.dataset.canvasAction = "fit-content";
      fitContent.disabled = state.busy || !active || !state.snapshot.nodes.length;
      fitContent.title = "Center and scale the Canvas view. Item positions stay unchanged.";
      fitContent.addEventListener("click", () => {
        try {
          const bounds = plane.getBoundingClientRect();
          void mutate({ viewport: fitCanvasViewport(state.snapshot.nodes, bounds.width, bounds.height) }, "Canvas view fitted. Item positions are unchanged.", { viewportAction: true }).then(() => {
            if (state.mounted && document.activeElement === document.body) target.querySelector('[data-canvas-action="fit-content"]')?.focus({ preventScroll: true });
          });
        } catch (error) { state.error = error; draw(); }
      });

      const fit = button("Reset", "button quiet canvas-toolbar-btn");
      fit.disabled = state.busy || !active;
      fit.addEventListener("click", () => mutate({ viewport: { x: 24, y: 24, zoom: 1 } }, "Canvas viewport reset."));

      viewGroup.append(zoomOut, zoomChip, zoomIn, tidy, fitContent, fit);
      toolbar.append(quickGroup, viewGroup);
      shell.append(toolbar);

      // Drag background to pan & mouse-wheel to zoom smoothly
      if (active) {
        let liveVp = { ...viewport };
        plane.addEventListener("pointerdown", (event) => {
          if (event.button !== 0 || event.target.closest(".canvas-workspace-node, .canvas-plane-empty, button, a, input, textarea, select")) return;
          event.preventDefault();
          plane.classList.add("is-panning");
          const start = { x: event.clientX, y: event.clientY, vpX: liveVp.x, vpY: liveVp.y };
          let nextX = liveVp.x;
          let nextY = liveVp.y;
          const onMove = (move) => {
            nextX = Math.round((start.vpX + (move.clientX - start.x)) * 100) / 100;
            nextY = Math.round((start.vpY + (move.clientY - start.y)) * 100) / 100;
            world.style.transform = `translate3d(${nextX}px, ${nextY}px, 0) scale(${liveVp.zoom})`;
          };
          const onUp = () => {
            plane.classList.remove("is-panning");
            window.removeEventListener("pointermove", onMove);
            window.removeEventListener("pointerup", onUp);
            if (nextX !== liveVp.x || nextY !== liveVp.y) {
              liveVp = { ...liveVp, x: nextX, y: nextY };
              mutate({ viewport: liveVp }, "Canvas panned.", { viewportAction: true });
            }
          };
          window.addEventListener("pointermove", onMove);
          window.addEventListener("pointerup", onUp, { once: true });
          cleanups.add(() => {
            window.removeEventListener("pointermove", onMove);
            window.removeEventListener("pointerup", onUp);
          });
        });
        plane.addEventListener("wheel", (event) => {
          if (event.target.closest(".canvas-workspace-node-body") && !event.ctrlKey && !event.metaKey) return;
          event.preventDefault();
          const factor = event.deltaY < 0 ? 1.1 : 0.9;
          const nextZoom = Math.round(clamp(liveVp.zoom * factor, 0.2, 3) * 100) / 100;
          if (nextZoom === liveVp.zoom) return;
          const rect = plane.getBoundingClientRect();
          const px = event.clientX - rect.left;
          const py = event.clientY - rect.top;
          const ratio = nextZoom / liveVp.zoom;
          liveVp = {
            x: Math.round((px - (px - liveVp.x) * ratio) * 100) / 100,
            y: Math.round((py - (py - liveVp.y) * ratio) * 100) / 100,
            zoom: nextZoom
          };
          world.style.transform = `translate3d(${liveVp.x}px, ${liveVp.y}px, 0) scale(${liveVp.zoom})`;
          zoomChip.textContent = `${Math.round(liveVp.zoom * 100)}%`;
          clearTimeout(wheelCommitTimer);
          wheelCommitTimer = setTimeout(() => {
            if (state.mounted && !state.busy && state.snapshot?.lifecycle === "active") {
              mutate({ viewport: liveVp }, `Zoom ${Math.round(liveVp.zoom * 100)}%.`, { viewportAction: true });
            }
          }, 320);
        }, { passive: false });
        cleanups.add(() => { clearTimeout(wheelCommitTimer); wheelCommitTimer = null; });
      }

      const edgeLayer = document.createElementNS("http://www.w3.org/2000/svg", "svg");
      edgeLayer.setAttribute("class", "canvas-edge-layer");
      edgeLayer.setAttribute("aria-hidden", "true");
      const byNode = new Map(state.snapshot.nodes.map((node) => [node.node_id, node]));
      for (const edge of state.snapshot.edges) {
        const source = byNode.get(edge.source_node_id);
        const target = byNode.get(edge.target_node_id);
        if (!source || !target) continue;
        const line = document.createElementNS("http://www.w3.org/2000/svg", "line");
        line.setAttribute("x1", String(clamp(source.x + source.width / 2, -MAX_RENDER_COORDINATE, MAX_RENDER_COORDINATE)));
        line.setAttribute("y1", String(clamp(source.y + source.height / 2, -MAX_RENDER_COORDINATE, MAX_RENDER_COORDINATE)));
        line.setAttribute("x2", String(clamp(target.x + target.width / 2, -MAX_RENDER_COORDINATE, MAX_RENDER_COORDINATE)));
        line.setAttribute("y2", String(clamp(target.y + target.height / 2, -MAX_RENDER_COORDINATE, MAX_RENDER_COORDINATE)));
        line.setAttribute("class", edge.directed ? "is-directed" : "");
        edgeLayer.append(line);
      }
      world.append(edgeLayer);

      for (const group of state.snapshot.groups) {
        const members = group.node_ids.map((id) => byNode.get(id)).filter(Boolean);
        if (!members.length) continue;
        const left = Math.min(...members.map((node) => node.x)) - 16;
        const top = Math.min(...members.map((node) => node.y)) - 36;
        const right = Math.max(...members.map((node) => node.x + node.width)) + 16;
        const bottom = Math.max(...members.map((node) => node.y + node.height)) + 16;
        const box = element("div", `canvas-group-box${group.collapsed ? " is-collapsed" : ""}`);
        box.style.left = `${clamp(left, -MAX_RENDER_COORDINATE, MAX_RENDER_COORDINATE)}px`;
        box.style.top = `${clamp(top, -MAX_RENDER_COORDINATE, MAX_RENDER_COORDINATE)}px`;
        box.style.width = `${clamp(right - left, MIN_RENDER_SIZE, MAX_RENDER_SIZE * 2)}px`;
        box.style.height = `${clamp(bottom - top, 42, MAX_RENDER_SIZE * 2)}px`;
        box.append(element("span", "", group.label || group.group_id));
        world.append(box);
      }

      for (const node of [...state.snapshot.nodes].sort((a, b) => a.z_index - b.z_index || a.node_id.localeCompare(b.node_id))) {
        const projected = projectCanvasNode(node);
        const card = element("article", `canvas-workspace-node kind-${node.node_kind}${state.selectedNodeId === node.node_id ? " is-selected" : ""}`);
        card.style.left = `${projected.x}px`;
        card.style.top = `${projected.y}px`;
        card.style.width = `${projected.width}px`;
        card.style.height = `${projected.height}px`;
        card.style.zIndex = String(node.z_index + 1);
        card.tabIndex = 0;
        card.dataset.nodeId = node.node_id;
        card.setAttribute("aria-label", `${human(node.node_kind)} node: ${nodeTitle(node)}`);
        const head = element("header", "canvas-workspace-node-head");
        const kindLabel = node.provenance_labels?.includes("web-preview")
          ? "App"
          : node.node_kind === "url"
            ? ({ image: "Image", svg: "SVG", video: "Video", audio: "Audio", pdf: "PDF", webpage: "Web" }[classifyUrl(node.reference_id).kind] || "Link")
            : human(node.node_kind);
        head.append(element("span", "canvas-node-kind", kindLabel), element("strong", "", nodeTitle(node)));
        if (projected.clipped) head.append(element("span", "canvas-node-bound", "bounded"));
        const expandCard = button("⤢", "button quiet canvas-card-expand");
        expandCard.title = "Expand item";
        expandCard.setAttribute("aria-label", `Expand ${nodeTitle(node)}`);
        expandCard.addEventListener("click", (ev) => {
          ev.stopPropagation();
          if (node.node_kind === "note") {
            openExpandDialog(nodeTitle(node), () => renderMarkdown(node.annotation || "Empty note"));
          } else if (node.node_kind === "url") {
            const direct = renderDirectUrlMedia(node.reference_id, { title: nodeTitle(node), tall: true, cleanups });
            openExpandDialog(nodeTitle(node), () => direct || renderNodeBody(node, false));
          } else if (node.node_kind === "artifact") {
            state.selectedNodeId = node.node_id;
            const cached = artifactMetaCache.get(node.reference_id);
            if (cached?.detail) {
              openExpandDialog(nodeTitle(node), () => renderRichArtifact({
                node, manifest: cached.detail.manifest, text: cached.text, truncated: cached.truncated,
                contentUrl: deps.artifactClient.nativeContentPath(node.reference_id), title: nodeTitle(node), tall: true, cleanups
              }));
            } else {
              previewArtifact(node);
            }
          } else {
            openExpandDialog(nodeTitle(node), () => renderNodeBody(node, false));
          }
        });
        head.append(expandCard);
        card.append(head, renderNodeBody(node, true));
        card.addEventListener("click", () => {
          if (state.browser.sessionId !== null && state.browser.nodeId !== node.node_id) closeBrowserSession();
          state.selectedNodeId = node.node_id;
          state.editor = "selection";
          resetArtifactPreview();
          draw();
        });
        card.addEventListener("keydown", (event) => {
          if (["Enter", " "].includes(event.key)) {
            event.preventDefault();
            state.selectedNodeId = node.node_id;
            if (state.browser.sessionId !== null && state.browser.nodeId !== node.node_id) closeBrowserSession();
            state.editor = "selection";
            draw();
          }
        });
        installDrag(card, node);
        installResize(card, node);
        world.append(card);
      }
      if (!state.snapshot.nodes.length) {
        const empty = element("div", "canvas-plane-empty");
        empty.append(
          element("span", "canvas-plane-mark", "AR"),
          element("strong", "", "Your Canvas is ready"),
          element("p", "", "Pin Markdown notes, photos, videos, HTML apps, SVG diagrams, PDFs, JSON/CSV data, or web pages — drag to arrange and expand anything full-screen.")
        );
        if (active) {
          const starters = element("div", "canvas-empty-actions");
          const startNote = button("+ Add note", "button primary");
          startNote.addEventListener("click", () => { state.editor = "add"; state.addKind = "note"; draw(); });
          const startMedia = button("Search local media", "button secondary");
          startMedia.addEventListener("click", () => { state.editor = "add"; state.addKind = "artifact"; localMediaDraft.open = true; draw(); });
          const startUrl = button("+ Web / Media URL", "button secondary");
          startUrl.addEventListener("click", () => { state.editor = "add"; state.addKind = "url"; draw(); });
          starters.append(startNote, startMedia, startUrl);
          empty.append(starters);
        }
        plane.append(empty);
      }
      plane.append(world);
      shell.append(plane);
      return shell;
    }

    function geometryFields(node) {
      const grid = element("div", "canvas-geometry-grid");
      const controls = {};
      for (const [name, labelText, minimum] of [
        ["x", "X", -1_000_000_000], ["y", "Y", -1_000_000_000],
        ["width", "Width", 1], ["height", "Height", 1], ["z_index", "Layer", 0]
      ]) {
        const control = input(node[name], { type: "number", min: minimum, step: name === "z_index" ? 1 : 0.1 });
        controls[name] = control;
        grid.append(field(labelText, control));
      }
      return { grid, controls };
    }

    function nodeForm(node = null) {
      const editing = node !== null;
      const kind = editing ? node.node_kind : state.addKind;
      const form = element("form", "canvas-editor-form");
      const labelControl = input(node?.label || "", { maxLength: 256 });
      const annotationControl = textarea(node?.annotation || "", 4096);
      let kindControl = null;
      if (!editing) {
        kindControl = element("select", "canvas-input");
        for (const value of NODE_KINDS) {
          const option = element("option", "", human(value));
          option.value = value;
          option.selected = value === kind;
          kindControl.append(option);
        }
        kindControl.addEventListener("change", () => { state.addKind = kindControl.value; draw(); });
        form.append(field("Node kind", kindControl, "The backend supports note, artifact, document, and URL nodes."));
      } else {
        form.append(field("Node kind", Object.assign(input(human(kind)), { readOnly: true })));
      }
      const referenceControl = kind === "note" ? null : input(
        node?.reference_id || (kind === "artifact" && hasSelectedArtifact ? selectedArtifactId : ""),
        { maxLength: 2048 }
      );
      const revisionControl = kind === "note" ? null : input(node?.reference_revision || "", { maxLength: 256 });
      form.append(field("Label", labelControl));
      if (referenceControl) {
        form.append(field(
          kind === "artifact" ? "Artifact identity" : kind === "url" ? "Web address" : "Document identity",
          referenceControl,
          kind === "url" ? "HTTP(S) only. Controlled browsing uses the selected navigation policy." : "The saved item’s ID. Adding it to Canvas does not duplicate the file."
        ));
        if (kind !== "artifact") form.append(field("Reference revision", revisionControl, "Leave empty only when the referenced authority permits a current revision."));
      }
      form.append(field(kind === "note" ? "Text" : "Annotation", annotationControl));
      const base = node || { x: 24, y: 24, width: 320, height: 180, z_index: state.snapshot.nodes.length };
      const geometry = geometryFields(base);
      form.append(geometry.grid);
      const provenance = input(node?.provenance_labels?.join(", ") || "", { maxLength: 1024 });
      const permissions = input(node?.permission_labels?.join(", ") || "", { maxLength: 1024 });
      form.append(field("Provenance labels", provenance, "Comma-separated presentation labels; not authorization."));
      form.append(field("Permission labels", permissions, "Visible labels only; they never grant access."));
      const actions = element("div", "canvas-editor-actions");
      const save = button(editing ? "Save node" : "Add node", "button primary");
      save.type = "submit";
      save.disabled = state.busy || state.snapshot.lifecycle !== "active";
      actions.append(save);
      if (editing) {
        const remove = button("Remove node", "button danger");
        remove.disabled = state.busy || state.snapshot.lifecycle !== "active";
        remove.addEventListener("click", () => {
          const affected = canvasIncidentRemoval(state.snapshot, node.node_id);
          if (!window.confirm(`Remove ${nodeTitle(node)}? ${affected.edgeIds.length} incident edge(s) and membership in ${affected.groupIds.length} group(s) will also be removed by the Canvas authority.`)) return;
          mutate({ removeNodeIds: [node.node_id] }, "Node and its incident relationships removed.");
          state.selectedNodeId = null;
          resetArtifactPreview();
        });
        actions.append(remove);
      }
      form.append(actions);
      form.addEventListener("submit", (event) => {
        event.preventDefault();
        try {
          const selectedKind = editing ? kind : kindControl.value;
          const next = makeCanvasNode({
            nodeId: editing ? node.node_id : deps.makeIdentity("node"),
            kind: selectedKind,
            referenceId: referenceControl?.value || "",
            referenceRevision: revisionControl?.value || "",
            label: labelControl.value,
            annotation: annotationControl.value,
            x: geometry.controls.x.value,
            y: geometry.controls.y.value,
            width: geometry.controls.width.value,
            height: geometry.controls.height.value,
            zIndex: geometry.controls.z_index.value,
            provenanceLabels: parseLabelList(provenance.value),
            permissionLabels: parseLabelList(permissions.value)
          });
          mutate({ upsertNodes: [next] }, editing ? "Node saved." : "Node added.");
          state.selectedNodeId = next.node_id;
          state.editor = "selection";
        } catch (error) {
          state.error = error;
          draw();
        }
      });
      if (!editing && kind === "artifact") {
        const wrap = element("div", "canvas-add-stack"); wrap.append(renderLocalMediaPanel(), fileHandoffPanel(), form); return wrap;
      }
      return form;
    }

    function renderEdges() {
      const section = element("section", "canvas-editor-section");
      section.append(element("h3", "", `Edges (${state.snapshot.edges.length})`));
      const list = element("div", "canvas-relationship-list");
      for (const edge of state.snapshot.edges) {
        const row = element("div", "canvas-relationship-row");
        row.append(element("code", "", `${edge.source_node_id} ${edge.directed ? "→" : "—"} ${edge.target_node_id}`));
        const labelControl = input(edge.label, { maxLength: 256 });
        labelControl.setAttribute("aria-label", `Label for ${edge.edge_id}`);
        const directed = input("", { type: "checkbox" });
        directed.checked = edge.directed;
        directed.setAttribute("aria-label", `${edge.edge_id} directed`);
        const save = button("Save", "button quiet");
        save.disabled = state.busy || state.snapshot.lifecycle !== "active";
        save.addEventListener("click", () => mutate({ upsertEdges: [{
          ...edge,
          label: labelControl.value,
          directed: directed.checked
        }] }, "Edge saved."));
        const remove = button("Remove", "button quiet");
        remove.disabled = state.busy || state.snapshot.lifecycle !== "active";
        remove.addEventListener("click", () => mutate({ removeEdgeIds: [edge.edge_id] }, "Edge removed."));
        row.append(labelControl, field("Directed", directed), save, remove);
        list.append(row);
      }
      section.append(list);
      if (state.snapshot.nodes.length >= 2) {
        const form = element("form", "canvas-inline-form");
        const source = element("select", "canvas-input");
        const target = element("select", "canvas-input");
        for (const node of state.snapshot.nodes) {
          for (const selected of [source, target]) {
            const option = element("option", "", nodeTitle(node));
            option.value = node.node_id;
            selected.append(option);
          }
        }
        target.selectedIndex = 1;
        const labelControl = input("", { maxLength: 256 });
        const directed = input("", { type: "checkbox" });
        directed.checked = true;
        const add = button("Add edge", "button secondary");
        add.type = "submit";
        add.disabled = state.busy || state.snapshot.lifecycle !== "active";
        form.append(field("From", source), field("To", target), field("Label", labelControl), field("Directed", directed), add);
        form.addEventListener("submit", (event) => {
          event.preventDefault();
          if (source.value === target.value) {
            state.error = "An edge must connect two distinct nodes.";
            draw();
            return;
          }
          mutate({ upsertEdges: [{
            schema_version: 1,
            edge_id: deps.makeIdentity("edge"),
            source_node_id: source.value,
            target_node_id: target.value,
            label: labelControl.value,
            directed: directed.checked
          }] }, "Edge added.");
        });
        section.append(form);
      }
      return section;
    }

    function renderGroups() {
      const section = element("section", "canvas-editor-section");
      section.append(element("h3", "", `Groups (${state.snapshot.groups.length})`));
      const list = element("div", "canvas-relationship-list");
      for (const group of state.snapshot.groups) {
        const row = element("form", "canvas-relationship-row canvas-group-editor");
        const labelControl = input(group.label, { maxLength: 256 });
        labelControl.setAttribute("aria-label", `Label for ${group.group_id}`);
        const collapsed = input("", { type: "checkbox" });
        collapsed.checked = group.collapsed;
        const members = element("div", "canvas-member-grid");
        const checks = [];
        for (const node of state.snapshot.nodes) {
          const check = input("", { type: "checkbox" });
          check.value = node.node_id;
          check.checked = group.node_ids.includes(node.node_id);
          checks.push(check);
          members.append(field(nodeTitle(node), check));
        }
        const save = button("Save group", "button quiet");
        save.type = "submit";
        save.disabled = state.busy || state.snapshot.lifecycle !== "active";
        const remove = button("Remove", "button quiet");
        remove.disabled = state.busy || state.snapshot.lifecycle !== "active";
        remove.addEventListener("click", () => mutate({ removeGroupIds: [group.group_id] }, "Group removed; member nodes retained."));
        row.append(
          element("code", "", group.group_id),
          labelControl,
          field("Collapsed", collapsed),
          element("small", "", `${group.node_ids.length} node(s)`),
          members,
          save,
          remove
        );
        row.addEventListener("submit", (event) => {
          event.preventDefault();
          const nodeIds = checks.filter((control) => control.checked).map((control) => control.value);
          mutate({ upsertGroups: [{
            ...group,
            label: labelControl.value,
            node_ids: nodeIds,
            collapsed: collapsed.checked
          }] }, "Group saved.");
        });
        list.append(row);
      }
      section.append(list);
      if (state.snapshot.nodes.length) {
        const form = element("form", "canvas-group-form");
        const labelControl = input("", { maxLength: 256 });
        const members = element("div", "canvas-member-grid");
        const checks = [];
        for (const node of state.snapshot.nodes) {
          const check = input("", { type: "checkbox" });
          check.value = node.node_id;
          checks.push(check);
          members.append(field(nodeTitle(node), check));
        }
        const add = button("Add group", "button secondary");
        add.type = "submit";
        add.disabled = state.busy || state.snapshot.lifecycle !== "active";
        form.append(field("Group label", labelControl), members, add);
        form.addEventListener("submit", (event) => {
          event.preventDefault();
          const nodeIds = checks.filter((control) => control.checked).map((control) => control.value);
          if (!nodeIds.length) {
            state.error = "Choose at least one node for the group.";
            draw();
            return;
          }
          mutate({ upsertGroups: [{
            schema_version: 1,
            group_id: deps.makeIdentity("group"),
            label: labelControl.value,
            node_ids: nodeIds,
            collapsed: false
          }] }, "Group added.");
        });
        section.append(form);
      }
      return section;
    }

    function renderInspector() {
      const aside = element("aside", "canvas-workspace-inspector");
      const tabs = element("div", "canvas-editor-tabs");
      for (const [id, label] of [["selection", "Selection"], ["add", "Add"], ["graph", "Graph"]]) {
        const control = button(label, `button quiet${state.editor === id ? " is-active" : ""}`);
        control.setAttribute("aria-pressed", String(state.editor === id));
        control.addEventListener("click", () => { state.editor = id; draw(); });
        tabs.append(control);
      }
      aside.append(tabs);
      if (state.editor === "add") {
        aside.append(element("h2", "", "Add to Canvas"), nodeForm());
      } else if (state.editor === "graph") {
        aside.append(renderEdges(), renderGroups());
      } else {
        const node = state.snapshot.nodes.find((item) => item.node_id === state.selectedNodeId) || null;
        const choose = element("select", "creator-input canvas-item-picker");
        choose.setAttribute("aria-label", "Canvas item");
        const placeholder = element("option", "", "Choose an item to preview"); placeholder.value = "";choose.append(placeholder);
        for (const item of state.snapshot.nodes) {
          const option = element("option", "", nodeTitle(item));option.value=item.node_id;option.title=`Item ID: ${item.node_id}`;choose.append(option);
        }
        choose.value=node?.node_id || "";
        choose.addEventListener("change", () => {
          const id=choose.value;
          if(state.browser.sessionId!==null && state.browser.nodeId!==id)closeBrowserSession();
          state.selectedNodeId=id || null;resetArtifactPreview();draw();
        });
        aside.append(choose);
        if (!node) {
          const metadata=element("details","canvas-item-editor");
          const facts=element("dl","canvas-facts");
          aside.append(
            element("h2", "", "Your Canvas"),
            element("p", "", "Choose a saved item above or select one on the Canvas to preview or edit it.")
          );
          for (const [label, value] of [
            ["Canvas", state.snapshot.canvas_id], ["Agent", state.snapshot.owner_capsule_id],
            ["Session", state.snapshot.session_id], ["Revision", state.snapshot.revision],
            ["Lifecycle", state.snapshot.lifecycle]
          ]) facts.append(element("dt", "", label), element("dd", "", value));
          metadata.append(element("summary","","Canvas technical details"),facts);aside.append(metadata);
        } else {
          aside.append(element("h2", "visually-hidden", nodeTitle(node)));
          if (["artifact", "url"].includes(node.node_kind)) {
            if (node.node_kind === "artifact") {
              aside.append(renderArtifactPreview(node));
            } else {
              const direct = renderDirectUrlMedia(node.reference_id, {
                title: nodeTitle(node),
                cleanups,
                onExpand: () => openExpandDialog(nodeTitle(node), () => renderDirectUrlMedia(node.reference_id, { title: nodeTitle(node), tall: true, cleanups }) || element("p", "", node.reference_id))
              });
              if (direct) aside.append(direct);
              aside.append(renderBrowserPanel(node));
            }
            const edit = element("details", "canvas-item-editor");
            edit.open = state.nodeEditorOpen.has(node.node_id);
            edit.append(element("summary", "", "Edit item"), renderNodeBody(node), nodeForm(node));
            edit.addEventListener("toggle", () => {
              if (!edit.isConnected) return;
              if (edit.open) state.nodeEditorOpen.add(node.node_id); else state.nodeEditorOpen.delete(node.node_id);
            });
            aside.append(edit);
          } else {
            const noteHead = element("div", "canvas-inspector-item-bar");
            noteHead.append(element("strong", "", nodeTitle(node)));
            if (node.node_kind === "note") {
              const exp = button("Expand", "button quiet canvas-mini-btn");
              exp.addEventListener("click", () => openExpandDialog(nodeTitle(node), () => renderMarkdown(node.annotation || "Empty note")));
              noteHead.append(exp);
            }
            aside.append(noteHead, renderNodeBody(node));
            const edit = element("details", "canvas-item-editor");
            edit.open = state.nodeEditorOpen.has(node.node_id);
            edit.append(element("summary", "", "Edit item"), nodeForm(node));
            edit.addEventListener("toggle", () => {
              if (!edit.isConnected) return;
              if (edit.open) state.nodeEditorOpen.add(node.node_id); else state.nodeEditorOpen.delete(node.node_id);
            });
            aside.append(edit);
          }
          if (node.node_kind === "document") {
            aside.append(element("p", "canvas-limitation-note", "This item links to the saved document version. Inline document viewing is not available here."));
          }
        }
      }
      return aside;
    }

    function renderViewportEditor() {
      const details = element("details", "canvas-viewport-editor");
      details.append(element("summary", "", "Canvas name and viewport"));
      const form = element("form", "canvas-inline-form");
      const name = input(state.snapshot.name, { maxLength: 256 });
      const x = input(state.snapshot.viewport.x, { type: "number", step: 0.1 });
      const y = input(state.snapshot.viewport.y, { type: "number", step: 0.1 });
      const zoom = input(state.snapshot.viewport.zoom, { type: "number", min: 0.01, max: 64, step: 0.05 });
      const save = button("Save view", "button secondary");
      save.type = "submit";
      save.disabled = state.busy || state.snapshot.lifecycle !== "active";
      form.append(field("Name", name), field("Viewport X", x), field("Viewport Y", y), field("Zoom", zoom), save);
      form.addEventListener("submit", (event) => {
        event.preventDefault();
        mutate({
          name: name.value,
          viewport: { x: finite(x.value), y: finite(y.value), zoom: finite(zoom.value, 1) }
        }, "Canvas name and viewport saved.");
      });
      details.append(form);
      return details;
    }

    function renderLifecycleEditor() {
      const details = element("details", "canvas-viewport-editor canvas-lifecycle-editor");
      details.append(element("summary", "", "Canvas lifecycle"));
      const body = element("div", "canvas-inline-form");
      if (state.snapshot.lifecycle === "deleted") {
        body.append(element("p", "canvas-limitation-note", "This Canvas was deleted. Its history is kept, but it can no longer be edited."));
        details.append(body);
        return details;
      }
      if (state.snapshot.lifecycle === "archived") {
        const reactivate = button(state.busy ? "Working..." : "Reactivate Canvas", "button primary");
        reactivate.disabled = state.busy || state.suspended;
        reactivate.addEventListener("click", () => transitionLifecycle("active", {
          success: "Canvas restored for editing."
        }));
        body.append(element("p", "canvas-limitation-note", "Reactivation restores revision-checked editing without creating a replacement Canvas."), reactivate);
      } else {
        const archiveRow = element("label", "creator-check");
        const archiveConfirmed = input("", { type: "checkbox" });
        archiveConfirmed.checked = state.archiveConfirmed;
        archiveConfirmed.disabled = state.busy;
        archiveRow.append(archiveConfirmed, document.createTextNode(" Archive this Canvas and make it read-only"));
        const archive = button(state.busy ? "Working..." : "Archive Canvas", "button secondary");
        archive.disabled = state.busy || state.suspended || !state.archiveConfirmed;
        archiveConfirmed.addEventListener("change", () => {
          state.archiveConfirmed = archiveConfirmed.checked;
          archive.disabled = state.busy || state.suspended || !state.archiveConfirmed;
        });
        archive.addEventListener("click", () => transitionLifecycle("archived", {
          success: "Canvas archived and made read-only."
        }));
        body.append(archiveRow, archive);
      }
      const exact = `delete:${state.snapshot.canvas_id}`;
      const deleteInput = input(state.deleteConfirmation, { maxLength: exact.length });
      deleteInput.placeholder = exact;
      deleteInput.disabled = state.busy;
      const remove = button(state.busy ? "Working..." : "Delete Canvas", "button danger");
      remove.disabled = state.busy || state.suspended || state.deleteConfirmation !== exact;
      deleteInput.addEventListener("input", () => {
        state.deleteConfirmation = deleteInput.value;
        remove.disabled = state.busy || state.suspended || state.deleteConfirmation !== exact;
      });
      remove.addEventListener("click", () => transitionLifecycle("deleted", {
        confirmation: exact,
        success: "Canvas deleted after confirmation."
      }));
      body.append(field(`Type ${exact} to delete`, deleteInput, "Type this Canvas ID to confirm you are deleting the right Canvas. A record of the deletion is kept."), remove);
      details.append(body);
      return details;
    }

    function draw() {
      if (!state.mounted) return;
      for (const cleanup of cleanups) {
        try { cleanup(); } catch (error) { report("Canvas render cleanup", error); }
      }
      cleanups.clear();
      if (state.status === "loading") {
        target.replaceChildren(statusPanel("DURABLE CANVAS", "Resolving the selected workspace...", "Opening this agent’s saved Canvas…"));
        return;
      }
      if (state.status === "error") {
        const failure = statusPanel("CANVAS UNAVAILABLE", "This Canvas could not be opened.", typeof state.error === "string" ? state.error : humanError(state.error,{fallback:"This Canvas could not be opened.",readOnly:true}).message, "is-error");
        if (state.error && typeof state.error !== "string") { const details=technicalErrorDetails(state.error,{element}); if(details)failure.append(details); }
        const retry = button("Retry");
        retry.addEventListener("click", activate);
        failure.append(retry);
        target.replaceChildren(failure);
        return;
      }
      if (!state.snapshot) {
        target.replaceChildren(statusPanel("DURABLE CANVAS", "No Canvas is selected.", "No saved Canvas was found for this agent and session."));
        return;
      }
      if (pendingNodeId && state.snapshot.nodes.some((node) => node.node_id === pendingNodeId)) {
        state.selectedNodeId = pendingNodeId;
        pendingNodeId = null;
      }
      if (!state.snapshot.nodes.some((node) => node.node_id === state.selectedNodeId)) state.selectedNodeId = null;
      if (compact) {
        const focused = target.contains(document.activeElement) ? document.activeElement : null;
        const focusKey = focused?.dataset?.focusKey;
        const selection = typeof focused?.selectionStart === "number" ? [focused.selectionStart, focused.selectionEnd] : null;
        target.replaceChildren(renderCompanion());
        state.handle.canvasPresentation = { canvasId: state.snapshot.canvas_id, selectedNodeId: state.selectedNodeId };
        if (focusKey) {
          const next = [...target.querySelectorAll("[data-focus-key]")].find((item) => item.dataset.focusKey === focusKey);
          next?.focus({ preventScroll: true });
          if (selection && typeof next?.setSelectionRange === "function") next.setSelectionRange(...selection);
        }
        return;
      }
      const shell = element("section", "canvas-workspace-shell");
      state.handle.canvasPresentation = { canvasId: state.snapshot.canvas_id, selectedNodeId: state.selectedNodeId };
      const header = element("header", "canvas-workspace-header");
      const title = element("div", "canvas-workspace-title-group");
      const statsLine = `${state.snapshot.nodes.length} item${state.snapshot.nodes.length === 1 ? "" : "s"} · ${state.snapshot.edges.length} link${state.snapshot.edges.length === 1 ? "" : "s"} · ${state.snapshot.groups.length} group${state.snapshot.groups.length === 1 ? "" : "s"} · v${state.snapshot.revision}`;
      title.append(element("h2", "", state.snapshot.name), element("span", "canvas-header-stats", statsLine));
      const actions = element("div", "canvas-workspace-actions");
      actions.append(element("span", `status-chip ${state.snapshot.lifecycle === "active" ? "ready" : "warning"}`, human(state.snapshot.lifecycle)));
      const settingsToggle = button("Settings", `button quiet${state.settingsOpen ? " is-active" : ""}`);
      settingsToggle.setAttribute("aria-pressed", String(state.settingsOpen));
      settingsToggle.addEventListener("click", () => { state.settingsOpen = !state.settingsOpen; draw(); });
      const check = button("Refresh", "button secondary");
      check.disabled = state.busy || state.suspended;
      check.setAttribute("aria-busy", String(state.busy));
      check.addEventListener("click", refresh);
      actions.append(settingsToggle, check);
      header.append(title, actions);
      const notices = element("div", "canvas-workspace-notices");
      if (state.notice) notices.append(element("p", "canvas-notice", state.notice));
      if (state.error) notices.append(canvasError(state.error));
      if (state.snapshot.lifecycle === "archived") notices.append(element("p", "canvas-notice warning", "This Canvas is archived and read-only. Open Settings to reactivate."));
      if (state.snapshot.lifecycle === "deleted") notices.append(element("p", "canvas-notice warning", "This Canvas was deleted and is shown only for its saved history."));
      const layout = element("div", "canvas-workspace-layout");
      layout.append(renderPlane(), renderInspector());
      shell.append(header, notices);
      if (state.settingsOpen) {
        const settingsDrawer = element("div", "canvas-settings-drawer");
        settingsDrawer.append(renderViewportEditor(), renderLifecycleEditor());
        shell.append(settingsDrawer);
      }
      shell.append(layout);
      target.replaceChildren(shell);
    }

    async function activate() {
      activationController.abort();
      activationController = new AbortController();
      unsubscribe(); unsubscribe = () => {};
      releaseDocument(); releaseDocument = () => {};
      resetArtifactPreview();
      state.status = "loading";
      state.error = null;
      state.snapshot = null;
      draw();
      const capsuleId = deps.getSelectedCapsuleId();
      if (capsuleId === null) {
        state.status = "error";
        state.error = "Rocko is still starting. Wait a moment, then refresh.";
        draw();
        return;
      }
      try {
        const handle = await deps.workspaceRegistry.activate({ capsuleId }, { signal: activationController.signal });
        if (!state.mounted || activationController.signal.aborted) return;
        state.handle = handle;
        state.snapshot = handle.snapshot;
        if (handle.canvasPresentation?.canvasId === handle.canvasId) state.selectedNodeId = handle.canvasPresentation.selectedNodeId;
        if (handle.canvasId !== null) {
          const documentClient = deps.canvasClient.openDocument(handle.canvasId, {
            onSubscriberError: (error) => report("Canvas subscriber", error)
          });
          state.documentClient = documentClient;
          releaseDocument = deps.workspaceRegistry.ownResource(handle, () => documentClient.dispose());
          unsubscribe = documentClient.subscribe((snapshot) => {
            if (!state.mounted || state.suspended) return;
            try {
              state.snapshot = exactSnapshot(snapshot);
              handle.snapshot = snapshot;
              state.status = "ready";
              draw();
            } catch (error) {
              state.status = "error";
              state.error = error;
              report("Canvas snapshot", error);
              draw();
            }
          }, { emitCurrent: false });
          await documentClient.refresh({ signal: activationController.signal });
        }
        if (!state.mounted || activationController.signal.aborted) return;
        state.status = "ready";
        draw();
      } catch (error) {
        if (!state.mounted || error?.name === "AbortError" || error?.code === "workspace.stale_result") return;
        state.status = "error";
        state.error = error;
        report("Canvas activation", error);
        draw();
      }
    }

    activate();
    return {
      onProductState: synchronize,
      suspend() {
        if (!state.mounted || state.suspended) return;
        state.suspended = true;
        managedPreview.suspend();
        activationController.abort();
        artifactController?.abort();
        closeBrowserSession({ redraw: false });
        for (const cleanup of cleanups) cleanup();
        cleanups.clear();
      },
      resume() {
        if (!state.mounted || !state.suspended) return;
        state.suspended = false;
        managedPreview.resume();
        activate();
      },
      dispose() {
        if (!state.mounted) return;
        state.mounted = false;
        managedPreview.dispose();
        activationController.abort();
        artifactController?.abort();
        closeBrowserSession({ redraw: false });
        unsubscribe();
        try { releaseDocument(); } catch (error) { report("Canvas document disposal", error); }
        for (const cleanup of cleanups) {
          try { cleanup(); } catch (error) { report("Canvas cleanup", error); }
        }
        cleanups.clear();
        if (state.handle && !deps.workspaceRegistry.disposed) {
          try { deps.workspaceRegistry.suspend(state.handle); } catch (error) { report("Canvas workspace suspension", error); }
        }
      }
    };
  };
}

export function createCanvasWorkspaceRenderer(deps) {
  if (!deps || typeof deps !== "object") throw new TypeError("Canvas workspace dependencies are required");
  for (const name of ["panel", "getSelectedCapsuleId", "orchestratorSelector", "makeIdentity", "notify", "reportError"]) {
    if (typeof deps[name] !== "function") throw new TypeError(`${name} must be a function`);
  }
  for (const [name, methods] of [
    ["applicationClient", ["invoke"]],
    ["workspaceRegistry", ["activate", "ownResource", "suspend"]],
    ["canvasClient", ["openDocument"]],
    ["artifactClient", ["readDetail", "readTextPreview", "nativeContentPath"]]
  ]) {
    if (!deps[name] || methods.some((method) => typeof deps[name][method] !== "function")) {
      throw new TypeError(`${name} is incomplete`);
    }
  }
  return createRenderer(deps);
}
