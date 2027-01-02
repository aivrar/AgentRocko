import { emptyState, errorState, loadingState } from "./ui-states.js";

export const APP_ID_PATTERN = /^[a-z0-9][a-z0-9-]{1,63}$/;
export const BRIDGE_VERSION = 1;
export const APPS_PANEL_LIMITS = Object.freeze({
  maxSearchQueryChars: 200,
  maxUrlChars: 2048,
  maxAppMessageBytes: 262_144,
  maxHostMessageBytes: 1_048_576,
  maxMessageDepth: 16,
  maxConcurrentInvokes: 4,
  maxQueuedInvokes: 16,
  minFrameHeightPx: 180,
  maxFrameHeightPx: 2400,
  pollActiveMs: 2000,
  pollIdleMs: 3000,
});

const ACTIVE_STAGE_APP_KEY = "agent-rocko.active-canvas-app";

const REQUEST_ID_PATTERN = /^[A-Za-z0-9._-]{1,64}$/;
const LIGHT_THEME_IDS = new Set(["light", "daylight", "sand"]);

export function resolveBridgeTheme(rawTheme = null) {
  const candidate =
    typeof rawTheme === "string" && rawTheme.trim()
      ? rawTheme.trim().toLowerCase()
      : typeof document !== "undefined" && typeof document.documentElement?.dataset?.theme === "string"
        ? document.documentElement.dataset.theme.trim().toLowerCase()
        : "";
  return LIGHT_THEME_IDS.has(candidate) ? "light" : "dark";
}

export function resolveBridgeDensity(rawDensity = null) {
  const candidate =
    typeof rawDensity === "string" && rawDensity.trim()
      ? rawDensity.trim().toLowerCase()
      : typeof document !== "undefined" && typeof document.documentElement?.dataset?.density === "string"
        ? document.documentElement.dataset.density.trim().toLowerCase()
        : "";
  return candidate === "compact" ? "compact" : "normal";
}

export function validateAppId(value) {
  return typeof value === "string" && APP_ID_PATTERN.test(value);
}

export function validateGithubRepoUrl(raw) {
  if (typeof raw !== "string") return { ok: false, error: "Enter an HTTPS GitHub URL." };
  const trimmed = raw.trim();
  if (!trimmed || trimmed.length > APPS_PANEL_LIMITS.maxUrlChars) {
    return { ok: false, error: "GitHub URL is empty or too long." };
  }
  let url;
  try {
    url = new URL(trimmed);
  } catch {
    return { ok: false, error: "Enter a valid https://github.com/owner/repo URL." };
  }
  if (url.protocol !== "https:" || (url.hostname !== "github.com" && url.hostname !== "www.github.com")) {
    return { ok: false, error: "Only https://github.com/owner/repo URLs are allowed." };
  }
  if (url.username || url.password || url.search || url.hash || (url.port && url.port !== "443")) {
    return { ok: false, error: "Remove credentials, query strings, ports, or fragments from the URL." };
  }
  const segs = url.pathname.split("/").filter(Boolean);
  if (segs.length < 2) {
    return { ok: false, error: "Include both owner and repository name." };
  }
  if (segs[1].toLowerCase().endsWith(".git")) {
    return { ok: false, error: "Remove the trailing .git suffix from the URL." };
  }
  if (segs.length > 2 && !(segs.length >= 4 && segs[2] === "tree")) {
    return { ok: false, error: "Use https://github.com/owner/repo or .../tree/ref." };
  }
  return { ok: true, owner: segs[0], repo: segs[1], url: trimmed };
}

function measureDepth(value, limit, depth = 0) {
  if (depth > limit) return depth;
  if (value && typeof value === "object") {
    let maxD = depth;
    const entries = Array.isArray(value) ? value : Object.values(value);
    for (const child of entries) {
      const d = measureDepth(child, limit, depth + 1);
      if (d > maxD) maxD = d;
      if (maxD > limit) return maxD;
    }
    return maxD;
  }
  return depth;
}

export function validateBridgeMessage(raw, expectedAppId, expectedNonce) {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
    return { ok: false, reason: "Message must be an object" };
  }
  if (raw.protocol !== "rocko-app-bridge" || raw.version !== BRIDGE_VERSION) {
    return { ok: false, reason: "Unsupported bridge protocol or version" };
  }
  if (raw.app_id !== expectedAppId) {
    return { ok: false, reason: "Mismatched app_id" };
  }
  if (measureDepth(raw, APPS_PANEL_LIMITS.maxMessageDepth) > APPS_PANEL_LIMITS.maxMessageDepth) {
    return { ok: false, reason: "Message nesting depth exceeded" };
  }
  let serialized = "";
  try {
    serialized = JSON.stringify(raw);
  } catch {
    return { ok: false, reason: "Message is not serializable" };
  }
  if (new TextEncoder().encode(serialized).length > APPS_PANEL_LIMITS.maxAppMessageBytes) {
    return { ok: false, reason: "Message exceeds 256 KiB bridge limit" };
  }
  if (raw.type === "app.ready") {
    return { ok: true, message: raw };
  }
  if (typeof raw.session_nonce !== "string" || raw.session_nonce !== expectedNonce) {
    return { ok: false, reason: "Invalid session_nonce" };
  }
  if (raw.type === "app.invoke") {
    if (typeof raw.request_id !== "string" || !REQUEST_ID_PATTERN.test(raw.request_id)) {
      return { ok: false, reason: "Invalid request_id" };
    }
    if (typeof raw.tool !== "string" || !raw.tool) {
      return { ok: false, reason: "Missing tool name" };
    }
    return { ok: true, message: raw };
  }
  if (raw.type === "app.state.request") {
    return { ok: true, message: raw };
  }
  if (raw.type === "app.resize") {
    const height = Number(raw.height);
    if (!Number.isFinite(height) || height <= 0) {
      return { ok: false, reason: "Invalid resize height" };
    }
    return { ok: true, message: raw };
  }
  return { ok: false, reason: "Unsupported bridge message type" };
}

function generateNonce() {
  if (typeof crypto !== "undefined" && typeof crypto.getRandomValues === "function") {
    const bytes = new Uint8Array(16);
    crypto.getRandomValues(bytes);
    return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
  }
  return `${Date.now().toString(16)}${Math.random().toString(16).slice(2, 18)}`;
}

function formatBytes(value) {
  if (typeof value !== "number" || !Number.isFinite(value) || value < 0) return "Unknown";
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KiB`;
  return `${(value / (1024 * 1024)).toFixed(1)} MiB`;
}

function tierBadgeLabel(tier, isolate) {
  if (tier === 0) return "Tier 0 · Canvas";
  if (tier === 1) return "Tier 1 · Shared";
  return isolate ? "Tier 2 · Full Isolation" : "Tier 2 · Overlay";
}

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function unwrapResult(response) {
  if (
    response &&
    typeof response === "object" &&
    "result" in response &&
    response.result !== undefined &&
    !("app_id" in response) &&
    !("job_id" in response)
  ) {
    return response.result;
  }
  return response;
}

function apiCall(client, path, options = {}) {
  if (typeof client?.invoke === "function") {
    return client.invoke(path, options);
  }
  return client.request(path, options);
}

export function mountCanvasAppHost({
  host,
  app,
  client,
  theme = null,
  density = null,
  dashboardLevel = null,
  onClose = null,
  onOpenManager = null,
  notify = null,
}) {
  const appId = typeof app === "string" ? app : app?.app_id;
  if (!validateAppId(appId)) {
    throw new TypeError("mountCanvasAppHost requires a valid app_id");
  }
  const appName = (typeof app === "object" && app?.name) || appId;
  const sessionNonce = generateNonce();
  let activeThemeId =
    (typeof theme === "string" && theme.trim()) ||
    (typeof document !== "undefined" && document.documentElement?.dataset?.theme) ||
    "midnight";
  let activeTheme = resolveBridgeTheme(theme);
  let activeDensity = resolveBridgeDensity(density);
  let activeDashboardLevel =
    (typeof dashboardLevel === "string" && dashboardLevel.trim()) ||
    (typeof document !== "undefined" && document.documentElement?.dataset?.dashboardLevel) ||
    "standard";
  let frameReady = false;
  let cachedTools = [];
  let cachedState = {};
  let cachedActivity = [];
  let disposed = false;
  let suspended = false;
  let lastSeenRevision = (typeof app === "object" && Number(app?.state_revision)) || 0;
  let cachedRevision = 0;
  let lastChangeMs = Date.now();
  let inFlightInvokes = 0;
  let pollTimer = null;
  const abortController = new AbortController();

  const root = el("section", "apps-canvas-host");
  root.setAttribute("aria-label", `${appName} app stage`);

  const toolbar = el("div", "apps-canvas-toolbar");
  const titleWrap = el("div", "apps-canvas-title-wrap");
  const titleEl = el("strong", "apps-canvas-title", appName);
  const actorPill = el("span", "apps-codrive-pill", "Connecting…");
  actorPill.setAttribute("role", "status");
  actorPill.setAttribute("aria-live", "polite");
  actorPill.setAttribute("aria-atomic", "true");
  titleWrap.append(titleEl, actorPill);

  const actions = el("div", "apps-canvas-actions");
  const returnFocusBtn = el("button", "apps-skip-btn", "Return to Rocko toolbar");
  returnFocusBtn.type = "button";
  const reloadBtn = el("button", "button secondary compact", "Reload");
  reloadBtn.type = "button";
  actions.append(reloadBtn);
  if (typeof onOpenManager === "function") {
    const mgrBtn = el("button", "button secondary compact", "Apps");
    mgrBtn.type = "button";
    mgrBtn.addEventListener("click", () => onOpenManager());
    actions.append(mgrBtn);
  }
  if (typeof onClose === "function") {
    const closeBtn = el("button", "button secondary compact", "Close");
    closeBtn.type = "button";
    closeBtn.addEventListener("click", () => onClose());
    actions.append(closeBtn);
  }
  toolbar.append(titleWrap, actions);

  const noticeEl = el("div", "apps-codrive-notice");
  noticeEl.hidden = true;
  noticeEl.setAttribute("role", "status");

  const iframe = document.createElement("iframe");
  iframe.className = "apps-canvas-iframe";
  iframe.title = `${appName} — Rocko App`;
  iframe.setAttribute("sandbox", "allow-scripts allow-forms allow-downloads");
  iframe.referrerPolicy = "no-referrer";
  iframe.setAttribute("allow", "camera 'none'; microphone 'none'; geolocation 'none'");
  iframe.src = `/apps/${encodeURIComponent(appId)}/`;

  returnFocusBtn.addEventListener("click", () => reloadBtn.focus());
  root.append(toolbar, noticeEl, iframe, returnFocusBtn);
  if (host) {
    host.replaceChildren(root);
  }

  function postToFrame(payload) {
    if (disposed || !iframe.contentWindow) return;
    iframe.contentWindow.postMessage(payload, "*");
  }

  function updateActorPill(actor, tool, rev) {
    const who = (actor && actor.label) || "Ready";
    const t = tool ? ` · ${tool}` : "";
    actorPill.textContent = `${who}${t} · rev ${rev || 1}`;
  }

  async function fetchDetail({ poll = false } = {}) {
    if (disposed) return null;
    const qs = new URLSearchParams({ app_id: appId });
    if (poll && cachedRevision > 0) qs.set("since_revision", String(cachedRevision));
    const res = await apiCall(client, `/apps?${qs.toString()}`, {
      method: "GET",
      signal: abortController.signal,
      poll,
    });
    return unwrapResult(res);
  }

  function postHostInitPayload() {
    const hostOrigin =
      typeof window !== "undefined" && window.location?.origin ? window.location.origin : "";
    postToFrame({
      protocol: "rocko-app-bridge",
      version: BRIDGE_VERSION,
      type: "host.init",
      app_id: appId,
      session_nonce: sessionNonce,
      host_origin: hostOrigin,
      theme: activeTheme,
      theme_id: activeThemeId,
      density: activeDensity,
      dashboard_level: activeDashboardLevel,
      tools: cachedTools,
      state_revision: cachedRevision,
      initial_state: cachedState,
      recent_activity: cachedActivity,
    });
  }

  function cacheDetail(detail) {
    const revision = Number(detail?.state_revision || 0);
    if (!Number.isSafeInteger(revision) || revision < 1 || revision < lastSeenRevision) return false;
    cachedRevision = lastSeenRevision = revision;
    cachedTools = detail.tools || [];
    cachedState = detail.state || {};
    cachedActivity = detail.recent_activity || [];
    updateActorPill(detail.last_actor, detail.last_tool, revision);
    return true;
  }

  async function sendHostInit() {
    try {
      const detail = await fetchDetail({ poll: false });
      if (disposed || !cacheDetail(detail)) return;
      frameReady = true;
      postHostInitPayload();
    } catch (err) {
      if (!disposed) {
        actorPill.textContent = "Could not load app state";
        noticeEl.textContent = err?.message || "Failed to initialize app state.";
        noticeEl.hidden = false;
      }
    }
  }

  async function runPollCheck() {
    if (disposed || suspended) return;
    if (typeof document !== "undefined" && document.visibilityState === "hidden") return;
    try {
      const detail = await fetchDetail({ poll: true });
      if (!disposed && !suspended && Number(detail?.state_revision) > cachedRevision && cacheDetail(detail)) {
        lastChangeMs = Date.now();
        if (!frameReady) {
          frameReady = true;
          postHostInitPayload();
          return;
        }
        postToFrame({
          protocol: "rocko-app-bridge",
          version: BRIDGE_VERSION,
          type: "host.state.changed",
          app_id: appId,
          session_nonce: sessionNonce,
          state_revision: lastSeenRevision,
          changed_at_ns: detail.updated_at_ns || 0,
          actor: detail.last_actor || { kind: "system", id: "host", label: "Host" },
          tool: detail.last_tool || "",
          summary: "",
          state: detail.state || {},
          recent_activity: detail.recent_activity || [],
        });
      }
    } catch {
      // Silent backoff on transient poll failure; no retry storm.
    }
  }

  function schedulePoll() {
    if (disposed || suspended) return;
    clearTimeout(pollTimer);
    const delay =
      Date.now() - lastChangeMs < 30_000
        ? APPS_PANEL_LIMITS.pollActiveMs
        : APPS_PANEL_LIMITS.pollIdleMs;
    pollTimer = setTimeout(async () => {
      try {
        await runPollCheck();
      } finally {
        schedulePoll();
      }
    }, delay);
  }

  async function handleAppInvoke(msg) {
    if (inFlightInvokes >= APPS_PANEL_LIMITS.maxConcurrentInvokes) {
      postToFrame({
        protocol: "rocko-app-bridge",
        version: BRIDGE_VERSION,
        type: "host.invoke.error",
        app_id: appId,
        session_nonce: sessionNonce,
        request_id: msg.request_id,
        ok: false,
        code: "bridge.rate_limited",
        message: "Too many concurrent app calls; wait a moment and retry.",
        retryable: true,
      });
      return;
    }
    inFlightInvokes += 1;
    try {
      const body = {
        action: "invoke",
        app_id: appId,
        tool: msg.tool,
        arguments: msg.arguments && typeof msg.arguments === "object" ? msg.arguments : {},
      };
      if (msg.expected_revision != null) {
        body.expected_revision = msg.expected_revision;
      }
      const res = await apiCall(client, "/apps/actions", {
        method: "POST",
        body,
        signal: abortController.signal,
      });
      const data = unwrapResult(res);
      if (disposed) return;
      const revision = Number(data?.state_revision);
      if (!Number.isSafeInteger(revision) || revision < 1) {
        throw new Error("App response has no valid state revision.");
      }
      if (revision < lastSeenRevision) {
        // Existing frames apply every successful result as state. Settle without sending stale data.
        postToFrame({
          protocol: "rocko-app-bridge", version: BRIDGE_VERSION, type: "host.invoke.error",
          app_id: appId, session_nonce: sessionNonce, request_id: msg.request_id,
          ok: false, code: "apps.result_superseded", superseded: true, retryable: false,
          state_revision: revision, current_revision: lastSeenRevision,
          message: `Result at revision ${revision} was superseded by revision ${lastSeenRevision}.`,
        });
        return;
      }
      noticeEl.hidden = true;
      lastSeenRevision = revision;
      lastChangeMs = Date.now();
      updateActorPill(data?.actor, msg.tool, lastSeenRevision);
      postToFrame({
        protocol: "rocko-app-bridge",
        version: BRIDGE_VERSION,
        type: "host.invoke.result",
        app_id: appId,
        session_nonce: sessionNonce,
        request_id: msg.request_id,
        ok: true,
        result: data?.result,
        state_revision: revision,
        actor: data?.actor || { kind: "human", id: "local", label: "You" },
        recent_activity: data?.recent_activity || [],
      });
    } catch (err) {
      if (disposed) return;
      const details = err?.details || {};
      const code = err?.code || "apps.invoke_failed";
      postToFrame({
        protocol: "rocko-app-bridge",
        version: BRIDGE_VERSION,
        type: "host.invoke.error",
        app_id: appId,
        session_nonce: sessionNonce,
        request_id: msg.request_id,
        ok: false,
        code,
        message: err?.message || "App call failed.",
        retryable: code === "apps.revision_conflict",
        current_revision: details.current_revision,
      });
      if (code === "apps.revision_conflict") {
        noticeEl.textContent = "Updated by another caller just now. Showing latest state.";
        noticeEl.hidden = false;
        if (typeof notify === "function") {
          const message = noticeEl.textContent;
          Promise.resolve().then(() => notify(message)).catch(() => {});
        }
        fetchDetail({ poll: false }).then((latest) => {
          if (disposed || !cacheDetail(latest)) return;
          const actor = latest.last_actor || { kind: "agent", id: "rocko", label: "Another caller" };
          updateActorPill(actor, latest.last_tool, lastSeenRevision);
          noticeEl.textContent = `Updated by ${actor.label || "another caller"} just now. Showing latest state.`;
          postToFrame({
            protocol: "rocko-app-bridge",
            version: BRIDGE_VERSION,
            type: "host.state.changed",
            app_id: appId,
            session_nonce: sessionNonce,
            state_revision: lastSeenRevision,
            actor,
            state: latest.state || {},
            recent_activity: latest.recent_activity || [],
          });
        }).catch(() => {});
      }
    } finally {
      inFlightInvokes = Math.max(0, inFlightInvokes - 1);
    }
  }

  function onWindowMessage(event) {
    if (disposed) return;
    if (event.source !== iframe.contentWindow) return;
    if (event.origin !== "null") return;
    const verdict = validateBridgeMessage(event.data, appId, sessionNonce);
    if (!verdict.ok) return;
    const msg = verdict.message;
    if (msg.type === "app.ready") {
      sendHostInit();
      schedulePoll();
    } else if (msg.type === "app.invoke") {
      handleAppInvoke(msg);
    } else if (msg.type === "app.state.request") {
      sendHostInit();
    } else if (msg.type === "app.resize") {
      const requested = Number(msg.height);
      if (Number.isFinite(requested) && requested > 0) {
        const clamped = Math.min(
          APPS_PANEL_LIMITS.maxFrameHeightPx,
          Math.max(APPS_PANEL_LIMITS.minFrameHeightPx, Math.round(requested))
        );
        iframe.style.height = `${clamped}px`;
        iframe.style.minHeight = `${clamped}px`;
      }
    }
  }

  if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
    window.addEventListener("message", onWindowMessage);
  }
  reloadBtn.addEventListener("click", () => {
    iframe.src = `/apps/${encodeURIComponent(appId)}/?r=${Date.now()}`;
  });

  return {
    element: root,
    iframe,
    setAppearance({ theme: nextTheme = null, density: nextDensity = null, dashboardLevel: nextLevel = null } = {}) {
      if (disposed) return;
      if (nextTheme !== null) {
        activeThemeId = String(nextTheme);
        activeTheme = resolveBridgeTheme(nextTheme);
      }
      if (nextDensity !== null) activeDensity = resolveBridgeDensity(nextDensity);
      if (nextLevel !== null) activeDashboardLevel = String(nextLevel);
      if (frameReady) {
        if (cachedRevision === lastSeenRevision) postHostInitPayload();
        else sendHostInit();
      }
    },
    suspend() {
      suspended = true;
      clearTimeout(pollTimer);
    },
    resume() {
      if (disposed) return;
      suspended = false;
      clearTimeout(pollTimer);
      if (frameReady) {
        runPollCheck().finally(() => schedulePoll());
      } else {
        schedulePoll();
      }
    },
    dispose() {
      disposed = true;
      clearTimeout(pollTimer);
      abortController.abort();
      if (typeof window !== "undefined" && typeof window.removeEventListener === "function") {
        window.removeEventListener("message", onWindowMessage);
      }
      root.remove();
    },
  };
}

export function createAppsPanel({
  client,
  initialTab = "installed",
  initialAppId = null,
  initialPublishAppId = null,
  theme = null,
  density = null,
  dashboardLevel = null,
  navigate = null,
  notify = null,
  openInCanvas = null,
  storage = null,
}) {
  let disposed = false;
  let suspended = false;
  let busy = false;
  let currentTab = ["installed", "discover", "publish"].includes(initialTab) ? initialTab : "installed";
  let currentTheme = theme;
  let currentDensity = density;
  let currentDashboardLevel = dashboardLevel;
  let installedApps = [];
  let bundledApps = [];
  let appsRootPath = "";
  let searchResults = [];
  let searchStatus = "idle";
  let searchError = null;
  let activeCanvasHost = null;
  const readRememberedStageApp = () => {
    try {
      const saved = storage?.getItem?.(ACTIVE_STAGE_APP_KEY);
      return saved && validateAppId(saved) ? saved : null;
    } catch {
      return null;
    }
  };
  const writeRememberedStageApp = (appId) => {
    try {
      if (appId && validateAppId(appId)) storage?.setItem?.(ACTIVE_STAGE_APP_KEY, appId);
      else storage?.removeItem?.(ACTIVE_STAGE_APP_KEY);
    } catch {
      // Per-browser convenience only.
    }
  };
  let activeStageAppId =
    currentTab === "installed"
      ? (initialAppId && validateAppId(initialAppId) ? initialAppId : readRememberedStageApp())
      : null;
  let pendingPublishAppId =
    currentTab === "publish" && initialPublishAppId && validateAppId(initialPublishAppId)
      ? initialPublishAppId
      : null;
  let preflightData = null;
  const abortController = new AbortController();

  const root = el("div", "apps-workspace");

  // Focus-mode inline tabs (visible when global secondary tabs are hidden)
  const focusTabs = el("div", "apps-focus-tabs");
  focusTabs.setAttribute("role", "tablist");
  focusTabs.setAttribute("aria-label", "Apps sections");
  const focusButtons = {};
  for (const [id, label] of [
    ["installed", "Installed"],
    ["discover", "Discover & Wrap"],
    ["publish", "Publish"],
  ]) {
    const btn = el("button", "apps-focus-tab", label);
    btn.type = "button";
    btn.setAttribute("role", "tab");
    btn.addEventListener("click", () => switchTab(id));
    focusTabs.append(btn);
    focusButtons[id] = btn;
  }

  const offlineBanner = el(
    "div",
    "apps-offline-banner",
    "You are offline. Installed apps still run locally; GitHub search, install, and publish are unavailable."
  );
  offlineBanner.setAttribute("role", "status");
  offlineBanner.hidden = typeof navigator === "undefined" ? true : navigator.onLine !== false;

  const statusBanner = el("div", "apps-offline-banner");
  statusBanner.setAttribute("role", "status");
  statusBanner.hidden = true;

  const stageWrap = el("div", "apps-stage-wrap");
  stageWrap.hidden = true;

  const bodyEl = el("div", "apps-panel-body");

  // Dialogs
  const preflightDialog = document.createElement("dialog");
  preflightDialog.className = "apps-dialog";
  preflightDialog.addEventListener("cancel", (e) => {
    if (busy) e.preventDefault();
  });
  const removeDialog = document.createElement("dialog");
  removeDialog.className = "apps-dialog";
  removeDialog.addEventListener("cancel", (e) => {
    if (busy) e.preventDefault();
  });

  root.append(focusTabs, offlineBanner, statusBanner, stageWrap, bodyEl, preflightDialog, removeDialog);

  function reportNotice(message, { isError = false } = {}) {
    const text = String(message || "").trim();
    if (!text) return;
    if (isError) {
      statusBanner.textContent = text;
      statusBanner.hidden = false;
    } else {
      statusBanner.hidden = true;
      statusBanner.textContent = "";
    }
    if (typeof notify === "function") notify(text);
  }

  function isOffline() {
    return typeof navigator !== "undefined" && navigator.onLine === false;
  }

  function syncFocusTabs() {
    for (const [id, btn] of Object.entries(focusButtons)) {
      btn.setAttribute("aria-selected", String(id === currentTab));
    }
  }

  function switchTab(tabId, { publishAppId = null } = {}) {
    currentTab = tabId;
    pendingPublishAppId = tabId === "publish" ? publishAppId : null;
    if (activeCanvasHost) {
      activeCanvasHost.dispose();
      activeCanvasHost = null;
    }
    activeStageAppId = null;
    writeRememberedStageApp(null);
    stageWrap.hidden = true;
    bodyEl.hidden = false;
    statusBanner.hidden = true;
    syncFocusTabs();
    renderBody(publishAppId);
    if (typeof navigate === "function") {
      if (publishAppId && validateAppId(publishAppId)) {
        navigate("apps", tabId, { appId: publishAppId });
      } else {
        navigate("apps", tabId);
      }
    }
  }

  function openStage(app) {
    if (typeof openInCanvas === "function") {
      openInCanvas(app.app_id, app);
      return;
    }
    if (activeCanvasHost) {
      activeCanvasHost.dispose();
      activeCanvasHost = null;
    }
    activeStageAppId = app.app_id;
    writeRememberedStageApp(app.app_id);
    stageWrap.hidden = false;
    bodyEl.hidden = true;
    activeCanvasHost = mountCanvasAppHost({
      host: stageWrap,
      app,
      client,
      theme: currentTheme,
      density: currentDensity,
      dashboardLevel: currentDashboardLevel,
      notify,
      onClose() {
        if (activeCanvasHost) {
          activeCanvasHost.dispose();
          activeCanvasHost = null;
        }
        activeStageAppId = null;
        writeRememberedStageApp(null);
        stageWrap.hidden = true;
        bodyEl.hidden = false;
      },
    });
  }

  async function loadInstalled() {
    if (disposed) return;
    bodyEl.replaceChildren(loadingState("Loading installed apps…"));
    try {
      const res = await apiCall(client, "/apps", {
        method: "GET",
        readOnly: true,
        signal: abortController.signal,
      });
      const data = unwrapResult(res) || {};
      if (disposed) return;
      installedApps = Array.isArray(data.apps) ? data.apps : [];
      bundledApps = Array.isArray(data.bundled_apps) ? data.bundled_apps : [];
      appsRootPath = data.apps_root || "";
      renderBody(pendingPublishAppId);
      if (currentTab === "installed" && activeStageAppId) {
        const requestedId = activeStageAppId;
        activeStageAppId = null;
        const match = installedApps.find(
          (a) => a && a.app_id === requestedId && a.enabled !== false && a.status !== "error"
        );
        if (match && !activeCanvasHost) openStage(match);
        else if (!match) writeRememberedStageApp(null);
      }
    } catch (err) {
      if (!disposed) {
        bodyEl.replaceChildren(
          errorState(err, {
            fallback: "Could not load installed Rocko Apps.",
            readOnly: true,
            onRetry: () => {
              void loadInstalled();
            },
          })
        );
      }
    }
  }

  function showPreflightModal(preview) {
    preflightData = preview;
    const isUpdate = Boolean(preview.already_installed);
    preflightDialog.replaceChildren();
    const box = el("div", "apps-dialog-card");
    const heading = el(
      "h3",
      "apps-dialog-title",
      isUpdate ? `Update ${preview.name || preview.app_id}?` : `Install ${preview.name || preview.app_id}?`
    );
    const titleId = `preflight-app-title-${preview.app_id || "preview"}`;
    heading.id = titleId;
    preflightDialog.setAttribute("aria-labelledby", titleId);
    box.append(heading);

    const meta = el("dl", "apps-meta-list");
    const addRow = (k, v) => {
      meta.append(el("dt", "", k), el("dd", "apps-wrap-value", v));
    };
    addRow("App ID", `${preview.app_id} (schema v${preview.schema_version || 1})`);
    addRow("Version", preview.version || "—");
    addRow("Runtime tier", tierBadgeLabel(preview.tier, preview.isolate_from_shared));
    addRow("Download size", formatBytes(preview.download_bytes));
    addRow("Source", preview.source_label || preview.source_kind || "—");
    if (preview.source_commit) addRow("Verified commit", preview.source_commit);
    addRow(
      "Permissions",
      Array.isArray(preview.permissions) && preview.permissions.length
        ? preview.permissions.join(", ")
        : "None declared"
    );
    if (Array.isArray(preview.python_requirements) && preview.python_requirements.length) {
      addRow("Python packages", preview.python_requirements.join(", "));
    }
    box.append(meta);

    if (Number(preview.tier || 0) >= 1) {
      const trustWarn = el("div", "apps-component-warn");
      trustWarn.append(
        el(
          "p",
          "",
          "Security note: Python backend code in Tier 1/2 apps runs with Agent Rocko's local runtime permissions (not inside a separate OS sandbox). Install only apps from sources you trust."
        )
      );
      box.append(trustWarn);
    }

    if (Array.isArray(preview.missing_components) && preview.missing_components.length) {
      const warn = el("div", "apps-component-warn");
      warn.append(
        el(
          "p",
          "",
          "This app uses optional Rocko components that are not installed yet. Install them once into Rocko's shared store on E: so every app can reuse them:"
        )
      );
      for (const comp of preview.missing_components) {
        const row = el("div", "apps-component-row");
        row.append(el("span", "", `${comp.component_id} — Missing (install required)`));
        if (typeof navigate === "function") {
          const btn = el("button", "button secondary compact", "Install component");
          btn.type = "button";
          btn.addEventListener("click", () => {
            preflightDialog.close();
            navigate("models", "install", { componentId: comp.component_id });
          });
          row.append(btn);
        }
        warn.append(row);
      }
      box.append(warn);
    }

    const statusLine = el("div", "apps-dialog-status");
    box.append(statusLine);

    const footer = el("div", "apps-dialog-actions");
    const cancelBtn = el("button", "button secondary", "Cancel");
    cancelBtn.type = "button";
    const confirmBtn = el(
      "button",
      "button primary",
      isUpdate ? "Update app (keep data)" : "Confirm & install"
    );
    confirmBtn.type = "button";
    confirmBtn.disabled = false;
    if (isUpdate) {
      statusLine.textContent =
        "This app is already installed. Updating replaces app code in place and keeps your saved app data.";
    }

    cancelBtn.addEventListener("click", () => {
      if (!busy) preflightDialog.close();
    });
    confirmBtn.addEventListener("click", async () => {
      if (busy) return;
      busy = true;
      cancelBtn.disabled = true;
      confirmBtn.disabled = true;
      const appLabel = preview.name || preview.app_id;
      statusLine.textContent = isUpdate
        ? `Updating ${appLabel} (keeping saved data)…`
        : `Installing ${appLabel}…`;
      try {
        await apiCall(client, "/apps/actions", {
          method: "POST",
          body: { action: isUpdate ? "update" : "install", plan_id: preview.plan_id },
          timeoutMs: 600_000,
          signal: abortController.signal,
        });
        preflightDialog.close();
        reportNotice(isUpdate ? `Updated ${appLabel}.` : `Installed ${appLabel}.`);
        currentTab = "installed";
        pendingPublishAppId = null;
        syncFocusTabs();
        if (typeof navigate === "function") navigate("apps", "installed");
        await loadInstalled();
      } catch (err) {
        statusLine.replaceChildren(
          errorState(err, {
            fallback: isUpdate
              ? "Could not update this app. Your existing app and saved data were kept."
              : "Could not install this app. Nothing was added to Core Rocko.",
            readOnly: false,
          })
        );
        cancelBtn.disabled = false;
        confirmBtn.disabled = false;
      } finally {
        busy = false;
      }
    });

    footer.append(cancelBtn, confirmBtn);
    box.append(footer);
    preflightDialog.append(box);
    if (typeof preflightDialog.showModal === "function") {
      preflightDialog.showModal();
    } else {
      preflightDialog.setAttribute("open", "");
    }
  }

  function showRemoveModal(app) {
    removeDialog.replaceChildren();
    const box = el("div", "apps-dialog-card");
    const titleId = `remove-app-title-${app.app_id}`;
    const descId = `remove-app-desc-${app.app_id}`;
    const heading = el("h3", "apps-dialog-title", `Remove ${app.name || app.app_id}?`);
    heading.id = titleId;
    const warning = el(
      "p",
      "apps-danger-copy",
      `This deletes apps/${app.app_id}/ and permanently removes this app's saved database (data/app.sqlite3, ${formatBytes(
        app.data_size_bytes
      )}) and local overlay. Core Rocko, shared Rocko components, and other apps are not affected.`
    );
    warning.id = descId;
    removeDialog.setAttribute("aria-labelledby", titleId);
    removeDialog.setAttribute("aria-describedby", descId);

    const statusLine = el("div", "apps-dialog-status");
    const footer = el("div", "apps-dialog-actions");
    const cancelBtn = el("button", "button secondary", "Cancel");
    cancelBtn.type = "button";
    const deleteBtn = el("button", "button danger", "Delete app and data");
    deleteBtn.type = "button";

    cancelBtn.addEventListener("click", () => {
      if (!busy) removeDialog.close();
    });
    deleteBtn.addEventListener("click", async () => {
      if (busy) return;
      busy = true;
      cancelBtn.disabled = true;
      deleteBtn.disabled = true;
      statusLine.textContent = `Removing ${app.name || app.app_id} and deleting app data…`;
      try {
        await apiCall(client, "/apps/actions", {
          method: "POST",
          body: { action: "remove", app_id: app.app_id, expected_revision: app.revision },
          signal: abortController.signal,
        });
        if (activeStageAppId === app.app_id && activeCanvasHost) {
          activeCanvasHost.dispose();
          activeCanvasHost = null;
          activeStageAppId = null;
          stageWrap.hidden = true;
        }
        removeDialog.close();
        if (typeof notify === "function") notify(`Removed ${app.name || app.app_id}.`);
        await loadInstalled();
      } catch (err) {
        statusLine.replaceChildren(
          errorState(err, { fallback: "Could not remove this app.", readOnly: false })
        );
        cancelBtn.disabled = false;
        deleteBtn.disabled = false;
      } finally {
        busy = false;
      }
    });

    footer.append(cancelBtn, deleteBtn);
    box.append(heading, warning, statusLine, footer);
    removeDialog.append(box);
    if (typeof removeDialog.showModal === "function") {
      removeDialog.showModal();
    } else {
      removeDialog.setAttribute("open", "");
    }
  }

  async function runPreflight(payload, triggerBtn = null) {
    if (busy) return;
    busy = true;
    const prevDisabled = triggerBtn ? triggerBtn.disabled : false;
    const prevLabel = triggerBtn ? triggerBtn.textContent : "";
    if (triggerBtn) {
      triggerBtn.disabled = true;
      triggerBtn.textContent = "Checking…";
    }
    statusBanner.textContent = "Running app pre-flight check…";
    statusBanner.hidden = false;
    try {
      const res = await apiCall(client, "/apps/actions", {
        method: "POST",
        body: { action: "preflight", ...payload },
        timeoutMs: 120_000,
        signal: abortController.signal,
      });
      const preview = unwrapResult(res);
      statusBanner.hidden = true;
      statusBanner.textContent = "";
      if (!disposed && preview) showPreflightModal(preview);
    } catch (err) {
      reportNotice(err?.message || "Pre-flight check failed.", { isError: true });
    } finally {
      if (triggerBtn) {
        triggerBtn.textContent = prevLabel;
        triggerBtn.disabled = triggerBtn.dataset?.onlineOnly === "true" ? isOffline() : prevDisabled;
      }
      busy = false;
    }
  }

  function renderInstalledTab() {
    const wrap = el("div", "apps-section");
    const hdr = el("div", "apps-section-header");
    hdr.append(
      el("h2", "", "Installed Rocko Apps"),
      el("span", "apps-root-badge", appsRootPath ? `Root: ${appsRootPath}` : "Self-contained apps")
    );
    const refreshBtn = el("button", "button secondary compact", "Refresh");
    refreshBtn.type = "button";
    refreshBtn.addEventListener("click", () => loadInstalled());
    hdr.append(refreshBtn);
    wrap.append(hdr);

    if (!installedApps.length) {
      const emp = emptyState(
        "No apps installed",
        "Install the bundled Rocko App Manager, browse agent-rocko-app repositories, or paste a GitHub URL."
      );
      const discoverBtn = el("button", "button primary", "Discover apps");
      discoverBtn.type = "button";
      discoverBtn.addEventListener("click", () => switchTab("discover"));
      emp.append(discoverBtn);
      wrap.append(emp);
    } else {
      const grid = el("div", "apps-card-grid");
      for (const app of installedApps) {
        const card = el("article", "apps-card");
        const top = el("div", "apps-card-top");
        top.append(
          el("h3", "apps-card-title", app.name || app.app_id),
          el("span", "apps-tier-badge", tierBadgeLabel(app.tier, app.isolate_from_shared))
        );
        const sub = el(
          "div",
          "apps-card-sub",
          `${app.app_id} · v${app.version || "0.0.0"} · ${app.status === "ready" ? "Ready" : app.status}`
        );
        const desc = el("p", "apps-card-desc", app.description || "Self-contained Rocko App.");
        const acts = el("div", "apps-card-actions");

        const openBtn = el("button", "button primary compact", "Open in Canvas");
        openBtn.type = "button";
        openBtn.disabled = app.status === "error" || !app.enabled;
        openBtn.addEventListener("click", () => openStage(app));

        const toggleBtn = el(
          "button",
          "button secondary compact",
          app.enabled ? "Disable" : "Enable"
        );
        toggleBtn.type = "button";
        toggleBtn.addEventListener("click", async () => {
          if (busy) return;
          busy = true;
          toggleBtn.disabled = true;
          try {
            await apiCall(client, "/apps/actions", {
              method: "POST",
              body: {
                action: "enable",
                enabled: !app.enabled,
                app_id: app.app_id,
                expected_revision: app.revision,
              },
              signal: abortController.signal,
            });
            await loadInstalled();
          } catch (err) {
            reportNotice(err?.message || "Could not update app state.", { isError: true });
            toggleBtn.disabled = false;
          } finally {
            busy = false;
          }
        });

        const pubBtn = el("button", "button secondary compact", "Publish");
        pubBtn.type = "button";
        pubBtn.dataset.onlineOnly = "true";
        pubBtn.disabled = isOffline();
        pubBtn.addEventListener("click", () => {
          switchTab("publish", { publishAppId: app.app_id });
        });

        const rmBtn = el("button", "button danger compact", "Remove");
        rmBtn.type = "button";
        rmBtn.addEventListener("click", () => showRemoveModal(app));

        acts.append(openBtn, toggleBtn, pubBtn, rmBtn);
        card.append(top, sub, desc, acts);
        grid.append(card);
      }
      wrap.append(grid);
    }

    const uninstalledBundled = bundledApps.filter((b) => !b.installed);
    if (uninstalledBundled.length) {
      const bWrap = el("div", "apps-bundled-strip");
      bWrap.append(el("h3", "", "Bundled Starter Apps"));
      for (const b of uninstalledBundled) {
        const row = el("div", "apps-bundled-row");
        row.append(el("span", "", `${b.name} (${b.app_id}) — ${b.description}`));
        const installBtn = el("button", "button primary compact", "Preview & install");
        installBtn.type = "button";
        installBtn.addEventListener("click", () =>
          runPreflight({ source_kind: "bundled", bundled_app_id: b.app_id }, installBtn)
        );
        row.append(installBtn);
        bWrap.append(row);
      }
      wrap.append(bWrap);
    }

    return wrap;
  }

  function renderDiscoverTab() {
    const wrap = el("div", "apps-section");

    // 1. GitHub topic search
    const searchCard = el("section", "apps-form-card");
    searchCard.append(el("h3", "", "Search Community Apps (topic:agent-rocko-app)"));
    const sForm = el("form", "apps-inline-form");
    const sInput = document.createElement("input");
    sInput.type = "search";
    sInput.placeholder = "Search DAW, dashboard, notes, audio…";
    sInput.maxLength = APPS_PANEL_LIMITS.maxSearchQueryChars;
    sInput.setAttribute("aria-label", "Search agent-rocko-app repositories");
    const sBtn = el("button", "button primary", "Search GitHub");
    sBtn.type = "submit";
    sBtn.dataset.onlineOnly = "true";
    sBtn.disabled = isOffline();
    sForm.append(sInput, sBtn);

    const resultsWrap = el("div", "apps-search-results");
    sForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (busy || isOffline()) return;
      busy = true;
      searchStatus = "loading";
      resultsWrap.replaceChildren(loadingState("Searching GitHub for agent-rocko-app…"));
      try {
        const res = await apiCall(client, "/apps/actions", {
          method: "POST",
          body: { action: "search_github", query: sInput.value.trim(), topic: "agent-rocko-app" },
          signal: abortController.signal,
        });
        const data = unwrapResult(res) || {};
        searchResults = Array.isArray(data.items) ? data.items : [];
        searchStatus = "ready";
        searchError = null;
        renderSearchResults(resultsWrap);
      } catch (err) {
        searchStatus = "error";
        searchError = err;
        resultsWrap.replaceChildren(
          errorState(err, { fallback: "GitHub search failed.", readOnly: true })
        );
      } finally {
        busy = false;
      }
    });
    if (searchStatus === "ready") renderSearchResults(resultsWrap);
    else if (searchStatus === "error" && searchError) {
      resultsWrap.replaceChildren(errorState(searchError, { fallback: "GitHub search failed.", readOnly: true }));
    }
    searchCard.append(sForm, resultsWrap);

    // 2. Paste GitHub URL install
    const urlCard = el("section", "apps-form-card");
    urlCard.append(el("h3", "", "Install from GitHub URL (Pre-Flight Checked)"));
    const uForm = el("form", "apps-inline-form");
    const uInput = document.createElement("input");
    uInput.type = "url";
    uInput.placeholder = "https://github.com/owner/repo";
    uInput.maxLength = APPS_PANEL_LIMITS.maxUrlChars;
    uInput.setAttribute("aria-label", "GitHub repository URL");
    const refInput = document.createElement("input");
    refInput.type = "text";
    refInput.placeholder = "Branch or SHA (optional)";
    refInput.maxLength = 128;
    refInput.setAttribute("aria-label", "Git branch or commit SHA (optional)");
    const uBtn = el("button", "button primary", "Check app");
    uBtn.type = "submit";
    uBtn.dataset.onlineOnly = "true";
    uBtn.disabled = isOffline();
    const uErr = el("div", "apps-field-error");
    uForm.append(uInput, refInput, uBtn);
    uForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const check = validateGithubRepoUrl(uInput.value);
      if (!check.ok) {
        uErr.textContent = check.error;
        return;
      }
      uErr.textContent = "";
      await runPreflight(
        {
          source_kind: "github",
          repo_url: check.url,
          ref: refInput.value.trim() || undefined,
        },
        uBtn
      );
    });
    urlCard.append(uForm, uErr);

    // 3. Wrap External GitHub Repo or Create Local Starter App
    const wrapCard = el("section", "apps-form-card");
    wrapCard.append(el("h3", "", "Create New App or Wrap an External GitHub Repo"));
    const wForm = el("form", "apps-stack-form");
    const wId = document.createElement("input");
    wId.placeholder = "app-id (lowercase, e.g. my-daw)";
    wId.maxLength = 64;
    wId.required = true;
    wId.setAttribute("aria-label", "App ID");
    const wName = document.createElement("input");
    wName.placeholder = "Display name (e.g. My Rocko DAW)";
    wName.maxLength = 80;
    wName.required = true;
    wName.setAttribute("aria-label", "App display name");
    const wRepo = document.createElement("input");
    wRepo.placeholder = "Optional external GitHub repo URL to wrap (leave blank for new local app)";
    wRepo.maxLength = 2048;
    wRepo.setAttribute("aria-label", "External GitHub repository URL to wrap (optional)");
    const wStatus = el("div", "apps-field-error");
    const wBtn = el("button", "button secondary", "Create / Wrap app");
    wBtn.type = "submit";
    wForm.append(wId, wName, wRepo, wBtn, wStatus);
    wForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (busy) return;
      const appId = wId.value.trim().toLowerCase();
      if (!validateAppId(appId)) {
        wStatus.textContent = "app_id must be lowercase letters, numbers, and hyphens (2–64 chars).";
        return;
      }
      const repoRaw = wRepo.value.trim();
      if (repoRaw) {
        if (isOffline()) {
          wStatus.textContent = "Wrapping a GitHub repository requires an internet connection. Leave the URL blank to create a local app.";
          return;
        }
        const check = validateGithubRepoUrl(repoRaw);
        if (!check.ok) {
          wStatus.textContent = check.error;
          return;
        }
      }
      wStatus.textContent = "";
      busy = true;
      try {
        if (repoRaw) {
          await apiCall(client, "/apps/actions", {
            method: "POST",
            body: {
              action: "wrap_github",
              app_id: appId,
              name: wName.value.trim() || appId,
              repo_url: repoRaw,
              isolate_from_shared: true,
            },
            signal: abortController.signal,
          });
        } else {
          await apiCall(client, "/apps/actions", {
            method: "POST",
            body: {
              action: "scaffold",
              app_id: appId,
              name: wName.value.trim() || appId,
              tier: 0,
            },
            signal: abortController.signal,
          });
        }
        reportNotice(`Created app ${appId}.`);
        currentTab = "installed";
        pendingPublishAppId = null;
        syncFocusTabs();
        if (typeof navigate === "function") navigate("apps", "installed");
        await loadInstalled();
      } catch (err) {
        wStatus.textContent = err?.message || "Could not create app.";
      } finally {
        busy = false;
      }
    });
    wrapCard.append(wForm);

    wrap.append(searchCard, urlCard, wrapCard);
    return wrap;
  }

  function renderSearchResults(container) {
    container.replaceChildren();
    if (!searchResults.length) {
      container.append(
        emptyState(
          "No matching apps found",
          "Try another keyword or paste a GitHub repository URL below."
        )
      );
      return;
    }
    for (const item of searchResults) {
      const row = el("div", "apps-search-row");
      const info = el("div", "apps-search-info");
      info.append(
        el("strong", "", item.full_name || "Repository"),
        el("p", "", item.description || "No description"),
        el("span", "apps-card-sub", `★ ${item.stars || 0} · ${item.license || "No license"}`)
      );
      const btn = el("button", "button primary compact", "Preview & install");
      btn.type = "button";
      btn.addEventListener("click", () =>
        runPreflight({ source_kind: "github", repo_url: item.html_url }, btn)
      );
      row.append(info, btn);
      container.append(row);
    }
  }

  function renderPublishTab(selectedAppId = null) {
    const wrap = el("div", "apps-section");
    if (!installedApps.length) {
      wrap.append(
        emptyState(
          "Nothing to publish yet",
          "Build or install a local app first, then publish it to GitHub."
        )
      );
      return wrap;
    }
    const card = el("section", "apps-form-card");
    card.append(
      el("h3", "", "Publish Rocko App to GitHub"),
      el(
        "p",
        "apps-card-desc",
        "Publishes with topic agent-rocko-app and clean commit attribution (no Co-Authored-By trailers). Private data/, .venv/, and .rocko/ are excluded and files are scanned for secrets."
      )
    );
    const form = el("form", "apps-stack-form");
    const select = document.createElement("select");
    select.setAttribute("aria-label", "Select app to publish");
    for (const app of installedApps) {
      const opt = document.createElement("option");
      opt.value = app.app_id;
      opt.textContent = `${app.name || app.app_id} (${app.app_id})`;
      if (selectedAppId && app.app_id === selectedAppId) opt.selected = true;
      select.append(opt);
    }
    const repoInput = document.createElement("input");
    repoInput.placeholder = "GitHub repository name";
    repoInput.setAttribute("aria-label", "GitHub repository name");
    repoInput.value = selectedAppId || installedApps[0].app_id;
    select.addEventListener("change", () => {
      repoInput.value = select.value;
    });
    const visSelect = document.createElement("select");
    visSelect.setAttribute("aria-label", "Visibility");
    for (const v of ["private", "public"]) {
      const opt = document.createElement("option");
      opt.value = v;
      opt.textContent = v === "public" ? "Public" : "Private";
      visSelect.append(opt);
    }
    const previewBtn = el("button", "button secondary", "Preview files & secret scan");
    previewBtn.type = "submit";
    previewBtn.dataset.onlineOnly = "true";
    previewBtn.disabled = isOffline();

    const previewBox = el("div", "apps-publish-preview");
    let previewGeneration = 0;
    const invalidatePreview = () => {
      previewGeneration++;
      previewBox.replaceChildren();
    };
    for (const control of [select, repoInput, visSelect]) {
      control.addEventListener("input", invalidatePreview);
      control.addEventListener("change", invalidatePreview);
    }
    form.append(select, repoInput, visSelect, previewBtn);
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (busy) return;
      busy = true;
      const previewedAppId = select.value;
      const previewedRepoName = repoInput.value.trim() || previewedAppId;
      const previewedVisibility = visSelect.value;
      const generation = ++previewGeneration;
      const matchesPreview = () => generation === previewGeneration && select.value === previewedAppId &&
        (repoInput.value.trim() || select.value) === previewedRepoName && visSelect.value === previewedVisibility;
      previewBox.replaceChildren(loadingState("Scanning distributable files for secrets…"));
      try {
        const res = await apiCall(client, "/apps/actions", {
          method: "POST",
          body: {
            action: "publish_preview",
            app_id: previewedAppId,
            repo_name: previewedRepoName,
            visibility: previewedVisibility,
          },
          signal: abortController.signal,
        });
        if (!matchesPreview()) return invalidatePreview();
        const publishPreviewData = unwrapResult(res);
        previewBox.replaceChildren();
        if (publishPreviewData.publish_blocked) {
          previewBox.append(
            el(
              "p",
              "apps-danger-copy",
              `Publish blocked: detected ${publishPreviewData.secret_findings.length} potential secret(s). Remove them before publishing.`
            )
          );
        } else {
          previewBox.append(
            el(
              "p",
              "",
              `Ready (${previewedVisibility}): ${publishPreviewData.files.length} distributable file(s) for ${previewedRepoName}, 0 secrets detected, topic: ${publishPreviewData.topic}, clean attribution verified.`
            )
          );
          const pubBtn = el("button", "button primary", "Publish to GitHub");
          pubBtn.type = "button";
          pubBtn.dataset.onlineOnly = "true";
          pubBtn.disabled = isOffline();
          pubBtn.addEventListener("click", async () => {
            if (busy) return;
            if (!matchesPreview()) return invalidatePreview();
            busy = true;
            pubBtn.disabled = true;
            try {
              const pRes = await apiCall(client, "/apps/actions", {
                method: "POST",
                body: {
                  action: "publish",
                  app_id: previewedAppId,
                  repo_name: previewedRepoName,
                  visibility: previewedVisibility,
                },
                signal: abortController.signal,
              });
              const receipt = unwrapResult(pRes);
              previewBox.append(
                el("p", "", `Published: ${receipt.html_url || receipt.repository || "done"}`)
              );
            } catch (err) {
              previewBox.append(
                errorState(err, { fallback: "Could not publish app to GitHub.", readOnly: false })
              );
              pubBtn.disabled = false;
            } finally {
              busy = false;
            }
          });
          previewBox.append(pubBtn);
        }
      } catch (err) {
        previewBox.replaceChildren(
          errorState(err, { fallback: "Could not prepare publish preview.", readOnly: true })
        );
      } finally {
        busy = false;
      }
    });
    card.append(form, previewBox);
    wrap.append(card);
    return wrap;
  }

  function renderBody(selectedPublishId = null) {
    if (disposed) return;
    syncFocusTabs();
    if (currentTab === "installed") {
      bodyEl.replaceChildren(renderInstalledTab());
    } else if (currentTab === "discover") {
      bodyEl.replaceChildren(renderDiscoverTab());
    } else {
      bodyEl.replaceChildren(renderPublishTab(selectedPublishId));
    }
  }

  function onOnlineChange() {
    const offline = isOffline();
    offlineBanner.hidden = !offline;
    for (const btn of root.querySelectorAll('button[data-online-only="true"]')) {
      btn.disabled = offline;
    }
  }

  if (typeof window !== "undefined") {
    window.addEventListener("online", onOnlineChange);
    window.addEventListener("offline", onOnlineChange);
  }
  syncFocusTabs();
  loadInstalled();

  return {
    element: root,
    mount(container) {
      if (container) container.replaceChildren(root);
    },
    setAppearance(appearance = {}) {
      if (appearance.theme !== undefined) currentTheme = appearance.theme;
      if (appearance.density !== undefined) currentDensity = appearance.density;
      if (appearance.dashboardLevel !== undefined) currentDashboardLevel = appearance.dashboardLevel;
      activeCanvasHost?.setAppearance?.(appearance);
    },
    unmount() {
      root.remove();
    },
    suspend() {
      suspended = true;
      activeCanvasHost?.suspend();
    },
    resume() {
      if (disposed) return;
      suspended = false;
      activeCanvasHost?.resume();
    },
    dispose() {
      disposed = true;
      abortController.abort();
      if (typeof window !== "undefined") {
        window.removeEventListener("online", onOnlineChange);
        window.removeEventListener("offline", onOnlineChange);
      }
      if (activeCanvasHost) {
        activeCanvasHost.dispose();
        activeCanvasHost = null;
      }
      if (preflightDialog.open) preflightDialog.close();
      if (removeDialog.open) removeDialog.close();
      root.remove();
    },
  };
}
