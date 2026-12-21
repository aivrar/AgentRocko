"use strict";

import { CLI_ACCOUNT_NAMES } from "./setup-options.js";

const ACTIVE_PHASES = new Set(["starting", "waiting", "running"]);
const ALL_PHASES = new Set(["starting", "waiting", "running", "completed", "failed", "cancelled", "timeout"]);
const MAX_CARDS = 32;
const POLL_MS = 1200;

const cards = new Map();

export function resetChatCliAuthCards() {
  for (const state of cards.values()) {
    if (state.timer !== null) globalThis.clearTimeout(state.timer);
    try { state.popup?.close(); } catch { /* Popup already closed. */ }
  }
  cards.clear();
}

export function validateChatCliAuthJob(value, transport, role) {
  if (
    !value || typeof value.job_id !== "string" || value.job_id.length > 128 ||
    value.role !== role || !ALL_PHASES.has(value.phase) ||
    typeof value.requires_code !== "boolean" ||
    typeof value.detail !== "string" || value.detail.length > 2048 ||
    (value.device_code !== null && (typeof value.device_code !== "string" || value.device_code.length > 128))
  ) {
    throw new Error("Invalid CLI sign-in status");
  }
  if (value.sign_in_url !== null) {
    const url = new URL(value.sign_in_url);
    const devicePage = {
      codex_cli: "auth.openai.com/codex/device",
      grok_cli: "accounts.x.ai/oauth2/device",
    }[transport];
    const official = devicePage
      ? !url.hash && url.hostname + url.pathname.replace(/\/$/, "") === devicePage
      : transport === "antigravity_cli"
        ? !url.hash && url.hostname === "accounts.google.com" && url.pathname === "/o/oauth2/auth"
        : ["claude.ai", "claude.com", "platform.claude.com"].includes(url.hostname);
    if (url.protocol !== "https:" || url.username || url.password || (url.port && url.port !== "443") || !official || value.sign_in_url.length > 8192) {
      throw new Error("Invalid official sign-in URL");
    }
  }
  if (value.seconds_remaining !== undefined && (!Number.isSafeInteger(value.seconds_remaining) || value.seconds_remaining < 0)) {
    throw new Error("Invalid sign-in countdown");
  }
  return value;
}

function getCardState(notice, applicationClient, documentRef) {
  const offerId = notice.value.job_id;
  let state = cards.get(offerId);
  if (!state) {
    if (cards.size >= MAX_CARDS) {
      const oldestKey = cards.keys().next().value;
      const oldest = cards.get(oldestKey);
      if (oldest?.timer !== null) globalThis.clearTimeout(oldest.timer);
      cards.delete(oldestKey);
    }
    state = {
      offerId,
      transport: notice.value.transport,
      role: notice.value.role,
      alreadySignedIn: Boolean(notice.value.already_signed_in),
      available: true,
      installed: true,
      provider: null,
      job: null,
      openedUrl: null,
      popup: null,
      codeDraft: "",
      codeJobId: null,
      busy: false,
      reading: null,
      checked: false,
      epoch: 0,
      feedback: "",
      timer: null,
      client: applicationClient,
      documentRef,
      mounted: null,
    };
    cards.set(offerId, state);
  } else {
    state.client = applicationClient;
    state.documentRef = documentRef;
  }
  return state;
}

function isActive(job) {
  return Boolean(job && ACTIVE_PHASES.has(job.phase));
}

function closePopup(state) {
  try { state.popup?.close(); } catch { /* Browser already closed the tab. */ }
  state.popup = null;
}

function reservePopup(state) {
  try {
    state.popup = state.documentRef?.defaultView?.open("about:blank", "_blank") ?? null;
    if (state.popup) state.popup.opener = null;
  } catch {
    closePopup(state);
  }
}

function clearCode(state) {
  state.codeDraft = "";
  state.codeJobId = null;
  if (state.mounted?.codeInput) state.mounted.codeInput.value = "";
}

function adoptJob(state, next, started = false) {
  const previous = state.job;
  const replaced = previous?.job_id !== next?.job_id;
  if (replaced || (isActive(previous) && !isActive(next)) || (previous?.requires_code && !next?.requires_code)) {
    clearCode(state);
  }
  if (replaced) {
    state.openedUrl = null;
    if (!started) closePopup(state);
  }
  state.job = next;
  if (next?.phase === "completed") {
    state.alreadySignedIn = true;
    closePopup(state);
  } else if (!isActive(next)) {
    closePopup(state);
  }
}

function clearPoll(state) {
  if (state.timer !== null) {
    globalThis.clearTimeout(state.timer);
    state.timer = null;
  }
}

function schedulePoll(state) {
  clearPoll(state);
  if (!isActive(state.job) || state.busy) return;
  state.timer = globalThis.setTimeout(() => {
    state.timer = null;
    void refreshStatus(state);
  }, POLL_MS);
}

function paintCard(state) {
  const ui = state.mounted;
  if (!ui) return;
  const name = CLI_ACCOUNT_NAMES[state.transport] ?? state.transport;
  const roleLabel = state.role === "reviewer" ? "Review profile" : "Primary profile";
  const job = state.job;
  const running = isActive(job);
  const savedProfile = Boolean(state.provider?.completed_profiles?.[state.role]);
  const signedIn = state.installed && (job?.phase === "completed" || (!running && (savedProfile || state.alreadySignedIn)));

  let statusText = "";
  if (!state.available) {
    statusText = state.feedback || "Portable CLI sign-in is unavailable in this session.";
  } else if (!state.installed) {
    statusText = `${name} CLI is not installed yet. Ask Rocko to install it first.`;
  } else if (running) {
    const remaining = Number.isSafeInteger(job.seconds_remaining) && job.seconds_remaining > 0
      ? ` (${job.seconds_remaining}s remaining)`
      : "";
    statusText = `${job.detail || `Starting official ${name} sign-in...`}${remaining}`;
  } else if (job?.phase === "completed") {
    statusText = `Signed in to ${name} (${roleLabel}). Models are refreshing in the background — send a chat message to use it.`;
  } else if (job && ["failed", "cancelled", "timeout"].includes(job.phase)) {
    statusText = job.detail || `Sign-in ${job.phase}. You can try again.`;
  } else if (signedIn) {
    statusText = `${name} (${roleLabel}) already has a saved sign-in. Click Sign in again to refresh or switch accounts.`;
  } else {
    statusText = `Click Sign in to open the official ${name} sign-in page. Links and codes stay strictly between this app and the official CLI — never in chat.`;
  }
  ui.status.textContent = statusText;

  ui.feedback.textContent = state.feedback;
  ui.feedback.hidden = !state.feedback;

  const hasUrl = running && job.phase !== "running" && Boolean(job.sign_in_url);
  ui.link.hidden = !hasUrl;
  if (hasUrl) {
    ui.link.href = job.sign_in_url;
    ui.link.textContent = state.openedUrl === job.sign_in_url ? "Open the sign-in page again" : "1. Open the sign-in page";
    if (state.popup) {
      try {
        if (!state.popup.closed) {
          state.popup.location.replace(job.sign_in_url);
          state.openedUrl = job.sign_in_url;
          ui.link.textContent = "Open the sign-in page again";
        }
        state.popup = null;
      } catch {
        closePopup(state);
      }
    }
  } else {
    ui.link.removeAttribute?.("href");
  }

  const hasDeviceCode = running && Boolean(job.device_code);
  ui.deviceCode.hidden = !hasDeviceCode;
  ui.deviceCode.textContent = hasDeviceCode ? `Device code: ${job.device_code}` : "";

  const wantsCode = running && job.phase === "waiting" && Boolean(job.requires_code);
  ui.codeWrap.hidden = !wantsCode;
  if (wantsCode && ui.codeInput.value !== state.codeDraft) {
    ui.codeInput.value = state.codeDraft;
  }
  ui.codeInput.disabled = !wantsCode || state.busy;

  ui.submit.hidden = !wantsCode;
  ui.submit.disabled = !wantsCode || state.busy;

  ui.start.hidden = running || !state.available || !state.installed;
  ui.start.disabled = state.busy || ui.start.hidden;
  ui.start.textContent = signedIn ? "Sign in again" : `Sign in to ${name}`;
  ui.start.className = signedIn ? "button secondary" : "button primary";

  ui.cancel.hidden = !running;
  ui.cancel.disabled = state.busy || !running;
}

async function refreshStatus(state) {
  if (!state.client) return;
  const readEpoch = state.epoch;
  if (state.reading?.epoch === readEpoch) return;
  const token = { epoch: readEpoch };
  state.reading = token;
  try {
    const result = await state.client.invoke("/models/fleet", {
      method: "POST",
      body: { action: "cli.auth.status" },
      readOnly: true,
    });
    if (state.epoch !== readEpoch) return;
    if (result?.schema_version !== 1 || typeof result.available !== "boolean") {
      throw new Error("Invalid CLI sign-in status");
    }
    state.checked = true;
    state.available = result.available;
    if (!result.available) {
      state.feedback = result.reason || "Portable CLI sign-in is unavailable in this session.";
      adoptJob(state, null);
    } else {
      if (!Array.isArray(result.providers) || result.providers.length > 4) {
        throw new Error("Invalid CLI provider status");
      }
      const provider = result.providers.find((row) => row.transport === state.transport) ?? null;
      state.provider = provider;
      state.installed = Boolean(provider?.installed);
      const jobs = Array.isArray(provider?.jobs) ? provider.jobs.filter((row) => row.role === state.role) : [];
      const latestJob = jobs.length ? validateChatCliAuthJob(jobs[jobs.length - 1], state.transport, state.role) : null;
      adoptJob(state, latestJob);
      if (state.installed && provider?.completed_profiles?.[state.role]) {
        state.alreadySignedIn = true;
      }
    }
  } catch (error) {
    if (state.epoch === readEpoch && isActive(state.job)) {
      state.feedback = error instanceof Error ? error.message : "Could not check sign-in progress.";
    }
  } finally {
    if (state.reading === token) state.reading = null;
    if (state.epoch === readEpoch) {
      paintCard(state);
      schedulePoll(state);
    }
  }
}

async function runAction(state, kind) {
  if (state.busy || !state.client) return;
  let body;
  if (kind === "start") {
    body = { action: "cli.auth.start", transport: state.transport, role: state.role, confirmed: true };
    state.openedUrl = null;
    closePopup(state);
    reservePopup(state);
  } else if (kind === "complete") {
    if (!state.job || !isActive(state.job) || !state.job.requires_code) return;
    const trimmed = state.codeDraft.trim();
    if (!trimmed || state.codeJobId !== state.job.job_id) {
      state.feedback = "Paste the authorization code from this sign-in attempt before submitting.";
      paintCard(state);
      return;
    }
    body = { action: "cli.auth.complete", job_id: state.job.job_id, code: trimmed };
  } else {
    if (!state.job) return;
    body = { action: "cli.auth.cancel", job_id: state.job.job_id };
    clearCode(state);
    closePopup(state);
  }
  state.epoch += 1;
  const actionEpoch = state.epoch;
  state.feedback = "";
  state.busy = true;
  clearPoll(state);
  paintCard(state);
  let shouldReconcile = false;
  try {
    const request = state.client.invoke("/models/fleet", { method: "POST", body, readOnly: false });
    if (kind === "complete") clearCode(state);
    const result = await request;
    if (state.epoch !== actionEpoch) return;
    if (result?.schema_version !== 1) throw new Error("Invalid CLI sign-in response");
    const job = validateChatCliAuthJob(result.job, state.transport, state.role);
    if (kind !== "start" && job.job_id !== body.job_id) {
      throw new Error("Sign-in response belongs to another attempt");
    }
    adoptJob(state, job, kind === "start");
  } catch (error) {
    if (state.epoch !== actionEpoch) return;
    closePopup(state);
    state.feedback = error instanceof Error ? error.message : "Sign-in request failed.";
    shouldReconcile = true;
  } finally {
    if (state.epoch === actionEpoch) {
      state.busy = false;
      paintCard(state);
      if (shouldReconcile) void refreshStatus(state);
      else schedulePoll(state);
    }
  }
}

export function renderChatCliAuthCard({ element, notice, applicationClient, navigate, documentRef = globalThis.document }) {
  const state = getCardState(notice, applicationClient, documentRef);
  const name = CLI_ACCOUNT_NAMES[state.transport] ?? state.transport;
  const titleText = state.role === "reviewer" ? `Sign in to ${name} (Review profile)` : `Sign in to ${name}`;

  const card = element("section", "conversation-team-result chat-cli-auth-card");
  card.dataset.cliSignIn = state.offerId;
  card.dataset.cliTransport = state.transport;

  const heading = element("strong", "", titleText);
  const status = element("p", "execution-history-note", "");
  status.setAttribute("role", "status");
  status.setAttribute("aria-live", "polite");

  const feedback = element("p", "inline-error", "");
  feedback.setAttribute("role", "alert");
  feedback.hidden = true;

  const link = element("a", "button primary", "1. Open the sign-in page");
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  link.hidden = true;
  link.addEventListener("click", () => {
    state.openedUrl = state.job?.sign_in_url ?? null;
    paintCard(state);
  });

  const deviceCode = element("p", "execution-history-note", "");
  deviceCode.hidden = true;

  const codeWrap = element("label", "creator-field", "");
  codeWrap.hidden = true;
  const codeLabel = element("span", "creator-field-label", "2. Paste the code here");
  const codeInput = element("input", "creator-input", "");
  codeInput.type = "password";
  codeInput.autocomplete = "off";
  codeInput.spellcheck = false;
  codeInput.maxLength = 4096;
  codeInput.setAttribute("aria-label", "Sign-in authorization code");
  codeInput.value = state.codeDraft;
  codeInput.addEventListener("input", () => {
    state.codeDraft = codeInput.value;
    state.codeJobId = codeInput.value ? (state.job?.job_id ?? null) : null;
  });
  const codeHelp = element("small", "creator-field-help",
    "Sent directly from this app to the official portable CLI and cleared immediately; never sent to chat.");
  codeWrap.append(codeLabel, codeInput, codeHelp);

  const actions = element("div", "creator-actions");
  const start = element("button", "button primary", `Sign in to ${name}`);
  start.type = "button";
  start.addEventListener("click", () => { void runAction(state, "start"); });

  const submit = element("button", "button primary", "3. Submit");
  submit.type = "button";
  submit.hidden = true;
  submit.addEventListener("click", () => { void runAction(state, "complete"); });

  const cancel = element("button", "button secondary", "Cancel sign-in");
  cancel.type = "button";
  cancel.hidden = true;
  cancel.addEventListener("click", () => { void runAction(state, "cancel"); });

  const openConnect = element("button", "button secondary", "Open Connect AI");
  openConnect.type = "button";
  openConnect.addEventListener("click", () => navigate("models", "connect"));

  actions.append(start, link, submit, cancel, openConnect);
  card.append(heading, status, feedback, deviceCode, codeWrap, actions);

  state.mounted = { status, feedback, link, deviceCode, codeWrap, codeInput, start, submit, cancel };
  paintCard(state);

  if (!state.checked && state.reading?.epoch !== state.epoch && !isActive(state.job) && state.client) {
    void refreshStatus(state);
  }
  return card;
}
