"use strict";

import { readSetupHardware } from "./setup-hardware.js";
import { createRuntimeUpdateClient } from "./runtime-update-client.js";
import { modelLabel } from "./saved-chat-activity.js";

const PROVIDERS = { codex_cli: "openai.codex-cli", grok_cli: "xai.grok-cli", claude_agent_sdk: "anthropic.claude-sdk", antigravity_cli: "google.antigravity-cli" };
export const CLI_ACCOUNT_NAMES = { codex_cli: "Codex", grok_cli: "Grok", claude_agent_sdk: "Claude", antigravity_cli: "Antigravity" };
const CLI_DEFAULT_BUDGET = 32768;
export const waitingForPrimary = "Your change is saved and will apply when the current task finishes.";
export function primarySaveMessage(result, kind) {
  const mode = result.primary_apply_mode ?? result.apply_mode;
  let message = mode === "when_idle" ? waitingForPrimary
    : result.installation_message ? result.installation_message
    : result.primary_apply_reason ? result.primary_apply_reason
    : mode === "live" ? "Saved. Your next message will use this model."
    : "Saved. Check the connection status for the running model.";
  if (kind === "local" && mode === "live") message = "Local model selected. Load the saved setup in Models > Load if needed.";
  if (kind === "lmstudio") message = "LM Studio connection saved.";
  for (const field of result.restart_fields ?? []) {
    const reason = result.not_applied?.[field];
    if (reason !== result.primary_apply_reason || !reason) message += ` Restart Rocko to apply ${field}${reason ? ` (${reason})` : ""}.`;
  }
  return message + " No account or model was contacted.";
}
export function cliModelRows(snapshot, transport) {
  const rows = snapshot?.cli_model_catalogs?.[transport]?.models;
  return (Array.isArray(rows) ? rows : []).slice(0, 128)
    .filter(row => typeof row.model === "string" && row.model.length <= 512 && Array.isArray(row.reasoning_efforts));
}
export function cliReasoningLevels(transport, model) {
  if (model?.reasoning_supported === false) return [];
  const allowed = transport === "codex_cli" ? ["none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra"]
    : (transport === "claude_agent_sdk" || transport === "antigravity_cli") ? ["low", "medium", "high", "xhigh", "max"] : ["low", "medium", "high", "xhigh"];
  const reported = Array.isArray(model?.reasoning_efforts) ? model.reasoning_efforts.filter(item => allowed.includes(item)) : [];
  return reported.length ? reported : allowed;
}
const GENERAL_HELP = "Inspect your current self-model, saved connections, available components and actual host resources using your read-only tools. Help me choose the next useful setup step for chat, workers and independent review. Explain missing information and resource limits. Use saved credentials when available and offer the connection form if a key is needed. Do not install, download, build or change settings until we agree on a specific reviewed step.";
const AUTH_TIMEOUT = "This sign-in ran out of time. Start again.";
const AUTH_MISSING = "This sign-in is no longer running. Start again.";
const AUTH_CHECK = "Check the sign-in again.";
const AUTH_LOST = "The connection was lost. Check the sign-in again.";

export function createSetupOptions({ container, documentRef, applicationClient, makeIdentity, getSnapshot, refreshStatus, onBusy, same, navigate, prepareChat, useLocalEndpoint }) {
  let active = true, busy = false, pending = null, waitingKind = null, selectedPath = "api", epoch = 0, draftLoaded = false, authProvider = null, authJob = null;
  let authTimer = null, authCountdown = null, authReading = null, authDeadline = null;
  let authCodeJob = null, authFinishedNow = false, authPopup = null, authOpenedUrl = null;
  let authNeedsRefresh = false, authCheckAgain = false, authFeedback = "";
  let externalBusy = false, localSetups = [];
  const runtimeUpdates = createRuntimeUpdateClient(applicationClient);
  let refreshJob = null, refreshPending = null, refreshTransport = null, refreshTimer = null, refreshUntil = 0, startupTransport = null;
  let refreshCatalogCheckedAt = null, startupCatalogCheckedAt = null;
  const accountComponent = transport => ({codex_cli:"cli.codex",grok_cli:"cli.grok",claude_agent_sdk:"cli.claude",antigravity_cli:"cli.antigravity"}[transport]);
  const startupActive = (data, transport) => Array.isArray(data.cli_updates?.components) && data.cli_updates.components.some(row =>
    row.component_id === accountComponent(transport) && ["checking", "downloading", "verifying", "activating"].includes(row.update_phase));
  const controllers = new Set(), inputs = [], buttons = [];
  const el = (tag, className = "", text = "") => { const node = documentRef.createElement(tag); node.className = className; node.textContent = text; return node; };
  const field = (parent, label, type, value, hint) => {
    const wrap = el("label", "creator-field"), input = el(type === "select" ? "select" : "input", "creator-input");
    if (type !== "select") input.type = type;
    input.value = value; input.setAttribute("aria-label", label); inputs.push(input);
    wrap.append(el("span", "creator-field-label", label), input, el("small", "creator-field-help", hint)); parent.append(wrap); return input;
  };
  const option = (input, value, label) => { const node = el("option", "", label); node.value = value; input.append(node); };
  const button = (label, action) => { const node = el("button", "button secondary", label); node.type = "button"; node.addEventListener("click", action); buttons.push(node); return node; };
  const note = el("p", "inline-notice", "Choose a setup path. Nothing is installed or contacted automatically.");
  note.setAttribute("role", "status"); note.setAttribute("aria-live", "polite");
  const cliPanel = el("section", "models-runtime-stack"), cliForm = el("div", "creator-form-grid cli-setup-grid");
  const cliSteps = el("p", "creator-help");
  cliPanel.append(el("h3", "", "Use your AI account"), cliSteps);
  const transport = field(cliForm, "AI account", "select", "codex_cli", "Choose the account you want to use for Chat.");
  for (const [value, label] of Object.entries(CLI_ACCOUNT_NAMES)) option(transport, value, label);
  transport.value = "codex_cli";
  const advertised = field(cliForm, "Model", "select", "configured-default", "");
  const modelHelp = advertised.parentNode.children[2];
  const reasoning = field(cliForm, "Reasoning level", "select", "", "Default is a good starting point. Higher levels can take longer; support depends on the model.");
  const reasoningHelp = reasoning.parentNode.children[2];
  const cliAdvanced = el("details", "creator-advanced cli-setup-advanced");
  cliAdvanced.append(el("summary", "", "Advanced: custom model and context"));
  const advancedForm = el("div", "creator-form-grid two"); cliAdvanced.append(advancedForm);
  const cliModel = field(advancedForm, "Custom model ID", "text", "configured-default", ""); cliModel.maxLength = 512;
  const tokens = field(advancedForm, "Context budget (tokens)", "number", String(CLI_DEFAULT_BUDGET), ""); tokens.min = "512"; tokens.max = "2097152"; tokens.step = "1";
  const metadata = el("p", "creator-help");
  const installStep = el("div", "models-runtime-stack");
  const quickModelRefresh = el("div", "models-runtime-stack");
  const modelRefreshBox = el("div", "models-runtime-stack");
  const modelRefreshHelp = el("p", "creator-help");
  const modelRefreshStatus = el("div", "models-runtime-stack");
  const modelRefreshNote = el("p", "creator-help"); modelRefreshNote.setAttribute("role", "status");
  const modelRefreshProgress = el("progress"); modelRefreshProgress.setAttribute("aria-label", "Updating account software and model list"); modelRefreshProgress.hidden = true;
  const refreshModels = button("Update account software and model list", startModelRefresh);
  const cancelRefresh = button("Cancel account update", cancelModelRefresh); cancelRefresh.hidden = true;
  modelRefreshBox.append(modelRefreshHelp, refreshModels);
  modelRefreshStatus.append(cancelRefresh, modelRefreshProgress, modelRefreshNote);
  cliAdvanced.append(modelRefreshBox);
  const cliSave = button("Use this model for chat", () => saveSettings("cli")); cliSave.className = "button primary";
  const cliCurrent = el("p", "creator-help", "This is your current chat model."); cliCurrent.setAttribute("aria-live", "polite");
  const cliActions = el("div", "creator-actions");
  cliActions.append(cliSave, cliCurrent);
  cliPanel.append(installStep, cliForm, metadata, quickModelRefresh, cliAdvanced);
  const authPanel = el("section", "models-runtime-stack"); cliPanel.append(authPanel);
  const authNote = el("p", "creator-help"); authNote.setAttribute("role", "status");
  const authTime = el("p", "creator-help"); authTime.hidden = true;
  const authProfile = field(advancedForm, "Sign-in profile", "select", "worker", "Primary is for your chat account. Review is a separate sign-in profile where supported.");
  option(authProfile, "worker", "Primary"); option(authProfile, "reviewer", "Review"); authProfile.value = "worker";
  const authScopeNote = el("p", "creator-help", "Codex, Grok and Antigravity use separate Primary and Review sign-in profiles.");
  const authOpen = el("div", "creator-actions");
  const authLink = el("a", "button primary", "1. Open the sign-in page"); authLink.target = "_blank"; authLink.rel = "noopener noreferrer"; authLink.hidden = true;
  authLink.addEventListener("click", () => { authOpenedUrl = authJob?.sign_in_url; labelAuthLink(); });
  authOpen.append(authLink);
  const authDevice = el("p", "creator-help");
  authPanel.append(authNote, authTime, authOpen, authDevice);
  const authCode = field(authPanel, "Sign-in authorization code", "password", "", "Only paste a code returned by this sign-in attempt. It is sent directly to the portable CLI and cleared immediately."); authCode.autocomplete = "off"; authCode.spellcheck = false; authCode.maxLength = 4096; authCode.parentNode.hidden = true;
  authCode.addEventListener("input", () => { authCodeJob = authCode.value ? authJob?.job_id : null; });
  authCode.parentNode.children[0].textContent = "2. Paste the code here";
  const authStart = button("Sign in", () => authAction("start"));
  const authRefresh = button("Check saved sign-in status", () => readSavedAuth({ manual: true }));
  const authComplete = button("3. Submit", () => authAction("complete"));
  const authCancel = button("Cancel sign-in", () => authAction("cancel"));
  const authActions = el("div", "creator-actions"); authActions.append(authComplete, authCancel);
  const authMaintenance = el("div", "creator-actions");
  cliAdvanced.append(authScopeNote, authMaintenance);
  authPanel.append(authActions);
  cliPanel.append(cliActions);

  const lmPanel = el("section", "models-runtime-stack"), lmForm = el("div", "creator-form-grid two");
  lmPanel.append(el("h3", "", "Connect LM Studio"), el("p", "creator-help", "Rocko's LM Studio SDK support manages model loading and unloading; inference uses the server API. LM Studio itself must be installed and its server running."));
  const lmOrigin = field(lmForm, "LM Studio server URL", "url", "http://127.0.0.1:1234", "Use the server address without /v1."); lmOrigin.maxLength = 2048;
  const lmBridge = field(lmForm, "Windows Python path", "text", "", "Optional WSL bridge to LM Studio on Windows: /mnt/c/.../python.exe. Leave blank when directly reachable."); lmBridge.maxLength = 4096;
  const linuxHost = () => applicationClient.hostPlatform?.() === "linux";
  const lmWindowsPython = () => linuxHost() ? "" : lmBridge.value.trim();
  const lmSave = button("Save LM Studio connection", () => saveSettings("lmstudio"));
  const lmActions = el("div", "creator-actions");
  lmActions.append(lmSave, button("Open LM Studio controls", () => navigate("models", "lmstudio")), button("Use its API for chat", () => {
    try { useLocalEndpoint(validOrigin(), lmWindowsPython()); } catch (error) { note.textContent = error.message; }
  }));
  lmPanel.append(lmForm, el("p", "creator-help", "Use its API for chat connects to a model you manage in LM Studio, including through the Windows bridge. Enter its actual loaded context; Rocko does not load or unload it. Saving SDK management separately does not select a primary model."), lmActions,
    button("Ask Rocko about LM Studio", () => help("Check my LM Studio connection and available models. Help me choose context, parallel requests and GPU settings that fit my hardware, then use the model for Chat or workers. Explain anything you cannot verify.")));

  const localPanel = el("section", "models-runtime-stack");
  const hostNote = el("p", "creator-help", "Hardware has not been checked. An unavailable GPU observation does not mean no GPU exists.");
  const gpuDetails = el("div", "models-runtime-stack");
  const localActions = el("div", "creator-actions");
  localActions.append(button("Check hardware", inspectHost), button("Load models", () => navigate("models", "load")), button("Engines", () => navigate("models", "engines")), button("Find models", () => navigate("models", "library")), button("Capacity", () => navigate("models", "capacity")));
  const localForm = el("div", "creator-form-grid");
  const localSetup = field(localForm, "Local primary setup", "select", "", "Choose a saved load setup. Saving it does not start a model.");
  option(localSetup, "", "Choose a saved load setup");
  const localSave = button("Use local setup for chat", () => saveSettings("local"));
  localActions.append(button("Show saved local setups", inspectLocalSetups), localSave);
  localPanel.append(el("h3", "", "Run models locally"), el("p", "creator-help", "Rocko can review available engines, search for models and prepare downloads or builds. Start with observed RAM, VRAM and active workloads; keep capacity for the UI and other tasks."), localForm, hostNote, gpuDetails, localActions,
    button("Ask Rocko to plan local models", () => help("Check my CPU, RAM, GPUs, available VRAM, installed engines and model files. Recommend a suitable llama.cpp or Buun setup, model size, context length and number of parallel requests. Explain anything you cannot verify. Review downloads or installations with me before changing anything.")));
  const general = el("div", "creator-actions");
  general.append(button("Ask Rocko to guide setup", () => help("")));
  container.append(cliPanel, lmPanel, localPanel, note, general);

  function needsAccountSoftware() {
    return authProvider?.installed === false;
  }
  function authActive(job = authJob) {
    return ["starting", "waiting", "running"].includes(job?.phase);
  }
  function authRemaining() {
    return authDeadline === null ? null : authDeadline - (documentRef.defaultView?.performance ?? globalThis.performance).now();
  }
  function otherProfileAttempt() {
    return authProvider?.jobs?.find(job => job.role !== authProfile.value && authActive(job));
  }
  function authPageLate() {
    return authActive() && !authJob.sign_in_url && Number.isSafeInteger(authJob.elapsed_seconds)
      && authJob.elapsed_seconds + (authJob.seconds_remaining * 1000 - authRemaining()) / 1000 >= 30;
  }
  function clearAuthCode() {
    authCode.value = ""; authCodeJob = null;
  }
  function savedAccount() {
    const worker = getSnapshot()?.harness?.saved?.settings?.cli?.worker;
    return worker?.transport === transport.value ? worker : null;
  }
  function currentChatModel() {
    const worker = savedAccount();
    return Boolean(worker && worker.model === cliModel.value.trim()
      && worker.reasoning_effort === reasoning.value && worker.context_tokens === Number(tokens.value));
  }
  function controls() {
    const ready = active && !busy && !externalBusy && Boolean(getSnapshot()?.available);
    const locked = Boolean(pending);
    const current = !pending && currentChatModel();
    const primary = getSnapshot()?.harness?.primary;
    const waiting = current && primary?.apply_mode === "when_idle";
    const oldModel = primary?.loaded_model ? modelLabel(primary.loaded_model, PROVIDERS[primary.loaded_transport]) : "";
    for (const input of inputs) if (input !== authCode) input.disabled = !ready || locked;
    for (const node of buttons) if (node !== authComplete) node.disabled = !ready || locked;
    cliSave.disabled = !ready || Boolean(pending && pending.kind !== "cli") || current;
    cliCurrent.hidden = !current;
    cliCurrent.textContent = waiting ? (oldModel
      ? `Saved; it applies when the current task finishes. Still using ${oldModel} now.` : waitingForPrimary)
      : "This is your current chat model.";
    lmSave.disabled = !ready || Boolean(pending && pending.kind !== "lmstudio");
    lmBridge.parentNode.hidden = linuxHost();
    localSave.disabled = !ready || Boolean(pending && pending.kind !== "local") || (!pending && !localSetups.some(row => row.name === localSetup.value));
    localSave.textContent = pending?.kind === "local" ? "Check local setup save" : "Use local setup for chat";
    cliSave.textContent = pending?.kind === "cli" ? "Check model save" : "Use this model for chat";
    lmSave.textContent = pending?.kind === "lmstudio" ? "Check LM Studio save" : "Save LM Studio connection";
    cliPanel.hidden = selectedPath !== "cli"; lmPanel.hidden = selectedPath !== "lmstudio"; localPanel.hidden = selectedPath !== "local";
    note.hidden = selectedPath === "api" || (selectedPath === "cli" && waiting && note.textContent.startsWith(waitingForPrimary));
    const name = CLI_ACCOUNT_NAMES[transport.value];
    cliModel.parentNode.children[2].textContent = `Choose a model above or enter its ID here. Use configured-default to keep the default shown for ${name}.`;
    tokens.parentNode.children[2].textContent = `Agent Rocko request budget. ${name} adds its own instructions. Leave room within the model limit.`;
    const missingSoftware = needsAccountSoftware();
    const otherAttempt = otherProfileAttempt();
    const review = authProfile.value === "reviewer";
    const running = authActive() && !authCheckAgain && !missingSoftware;
    const savedProfile = authProvider?.completed_profiles?.[authProfile.value];
    const savedSignIn = Boolean(savedProfile);
    // Only a saved record confirmed by a real chat reply reads as verified; older numeric records stay unverified.
    const signInVerified = Boolean(savedSignIn && ((Array.isArray(authProvider?.verified_profiles) && authProvider.verified_profiles.includes(authProfile.value)) || (typeof savedProfile === "object" && savedProfile.verified === true)));
    const signInRecorded = !missingSoftware && (authJob?.phase === "completed" || (!authActive() && savedSignIn));
    // Claude shares its login between roles, while verification belongs to the selected role.
    const otherClaudeRole = review ? "worker" : "reviewer";
    const sharedClaudeLogin = transport.value === "claude_agent_sdk" && Boolean(authProvider?.completed_profiles?.[otherClaudeRole]);
    const credentialFound = (!savedSignIn && sharedClaudeLogin)
      || Boolean(Array.isArray(authProvider?.credential_profiles) && authProvider.credential_profiles.includes(authProfile.value));
    const signInPresent = !missingSoftware && !authActive() && credentialFound;
    const signedIn = signInRecorded || signInPresent;
    const startTarget = signedIn ? authMaintenance : authActions;
    if (authStart.parentNode !== startTarget) startTarget.append(authStart);
    authStart.textContent = signedIn ? "Sign in again" : "Sign in";
    authStart.className = signedIn ? "button secondary" : "button primary";
    authStart.hidden = running || missingSoftware || Boolean(otherAttempt) || authNeedsRefresh || authCheckAgain;
    authStart.disabled = !ready || locked || authStart.hidden;
    cliSave.className = (signedIn && !review) || pending?.kind === "cli" ? "button primary" : "button secondary";
    const refreshTarget = running || otherAttempt || signedIn || authNeedsRefresh || authCheckAgain ? authActions : authMaintenance;
    if (authRefresh.parentNode !== refreshTarget) refreshTarget.append(authRefresh);
    const inputDisabled = !ready || locked || authCheckAgain;
    if (Boolean(authCode.disabled) !== inputDisabled) authCode.disabled = inputDisabled;
    if (Boolean(authComplete.disabled) !== inputDisabled) authComplete.disabled = inputDisabled;
    const codeHidden = !running || !authJob.requires_code;
    authCancel.hidden = !running;
    if (authComplete.hidden !== codeHidden) authComplete.hidden = codeHidden;
    if (authCode.parentNode.hidden !== codeHidden) authCode.parentNode.hidden = codeHidden;
    authOpen.hidden = !running || !authJob.sign_in_url || authJob.phase === "running";
    authLink.hidden = authOpen.hidden;
    authDevice.hidden = !running || !authJob.device_code || authJob.requires_code;
    const grokPrefilled = !authDevice.hidden && transport.value === "grok_cli" && authJob.sign_in_url &&
      new URL(authJob.sign_in_url).searchParams.get("user_code") === authJob.device_code;
    authDevice.textContent = authDevice.hidden ? "" : grokPrefilled || authJob.phase === "running"
      ? `Your code, if asked: ${authJob.device_code}`
      : `2. Enter this code on the sign-in page: ${authJob.device_code}.`;
    authNote.textContent = missingSoftware ? "Sign-in is available after step 1."
      : otherAttempt ? `A sign-in for ${otherAttempt.role === "worker" ? "Primary" : "Review"} is in progress. Finish or cancel it first.`
      : authJob?.phase === "timeout" ? AUTH_TIMEOUT
      : authCheckAgain ? AUTH_CHECK : authFeedback || (
      signInRecorded ? review ? (authFinishedNow ? "Review sign-in finished." : signInVerified ? "Review sign-in confirmed." : "A sign-in was completed earlier.") + " It is used when this account reviews work."
        : authFinishedNow ? "Sign-in finished. The first chat reply confirms the account."
        : signInVerified ? "Signed in and confirmed by a chat reply."
        : "A sign-in was completed earlier; the first chat reply confirms it still works."
      : running ? authJob.requires_code ? `Finish signing in to ${name} using the steps below.`
        : authPageLate() ? "The sign-in page has not appeared yet. If this continues, cancel, update the account software and try again."
        : grokPrefilled && authJob.phase !== "running" ? "Approve the sign-in in your browser."
        : authJob.sign_in_url && authJob.phase !== "running" ? `Finish signing in to ${name} in your browser. This page checks for completion automatically.`
        : authJob.phase === "running" ? `Finishing sign-in to ${name}…` : `Getting the ${name} sign-in page ready…`
      : authJob?.phase === "cancelled" ? signInPresent ? "Sign-in was cancelled. Your existing sign-in is still in place." : "Sign-in was cancelled."
      : authJob?.phase === "failed" ? signInPresent ? "The sign-in could not finish. Your existing sign-in is still in place, or you can sign in again."
        : "The sign-in could not finish. Start again."
      : signInPresent ? review ? "An existing sign-in was found. It is used when this account reviews work."
        : "An existing sign-in was found; the first chat reply confirms it still works."
      : `Sign in to ${name} if you haven't already. Your first chat reply checks model access.`);
    authScopeNote.textContent = transport.value === "claude_agent_sdk" ? "By default, Claude's portable profiles share one login. Sign-in history is shown for the selected profile." : "Codex, Grok and Antigravity use separate Primary and Review sign-in profiles.";

    const updating = startupTransport === transport.value || (refreshJob?.active && refreshTransport === transport.value);
    cliSteps.hidden = waiting && !missingSoftware;
    cliSteps.textContent = (missingSoftware
      ? `1. Install ${name} software. 2. Choose a model. 3. Sign in if needed. 4. Use this model, then open Chat.`
      : current ? "Open Chat to use your saved model."
      : "1. Choose an account and model. 2. Sign in if needed. 3. Use this model, then open Chat.") + " No model download or GPU is needed.";
    modelHelp.textContent = missingSoftware ? "The full model list is available after step 1. You can still use the default or enter a model ID in Advanced."
      : "Choose a model from the installed account software. Your plan determines access. A chat reply confirms it.";
    metadata.hidden = missingSoftware;
    refreshModels.textContent = refreshPending ? `Check ${CLI_ACCOUNT_NAMES[refreshTransport]} update request`
      : missingSoftware ? updating ? `Getting ${name} software…` : `Install ${name} software`
      : startupTransport ? `Updating ${CLI_ACCOUNT_NAMES[startupTransport]}…` : "Update account software and model list";
    refreshModels.className = missingSoftware ? "button primary" : "button secondary";
    modelRefreshHelp.textContent = missingSoftware ? `${name} software is needed for this account. Download size is unknown until checked.`
      : "Checks the selected account's software and model list. It may download an update; download size is unknown until checked. Your sign-in, chosen model and running chat are kept.";
    refreshModels.disabled = !ready || Boolean(pending) || Boolean(refreshJob?.active) || Boolean(startupTransport);
    cancelRefresh.hidden = !refreshJob?.active; cancelRefresh.disabled = !ready;
    modelRefreshProgress.hidden = !refreshJob?.active && !startupTransport && !(busy && refreshPending);
    const catalogStatus = getSnapshot()?.cli_model_catalogs?.[transport.value]?.status;
    const refreshBoxTarget = missingSoftware ? installStep
      : refreshPending || refreshJob?.active || startupTransport || !cliModelRows(getSnapshot(), transport.value).length || catalogStatus === "stale" ? quickModelRefresh : cliAdvanced;
    if (modelRefreshBox.parentNode !== refreshBoxTarget) refreshBoxTarget.append(modelRefreshBox);
    const statusTarget = missingSoftware ? installStep : quickModelRefresh;
    if (modelRefreshStatus.parentNode !== statusTarget) statusTarget.append(modelRefreshStatus);
    installStep.hidden = !missingSoftware;
    modelRefreshStatus.hidden = cancelRefresh.hidden && modelRefreshProgress.hidden && !modelRefreshNote.textContent;
    quickModelRefresh.hidden = refreshBoxTarget !== quickModelRefresh && (statusTarget !== quickModelRefresh || modelRefreshStatus.hidden);
    scheduleAuthRefresh();
    scheduleAuthCountdown();
    onBusy(busy, Boolean(pending));
  }
  async function invoke(path, options) {
    const controller = new AbortController(); controllers.add(controller);
    try { return await applicationClient.invoke(path, { timeoutMs: 15000, ...options, signal: controller.signal }); }
    finally { controllers.delete(controller); }
  }
  function scheduleModelRefresh() {
    if (refreshTimer !== null) clearTimeout(refreshTimer);
    refreshTimer = null;
    if (!active || (!refreshJob?.active && !startupTransport)) return;
    if (Date.now() >= refreshUntil) {
      modelRefreshNote.textContent = "The account update continues in the background. Check Settings > System > Runtime updates for its result.";
      if (startupTransport) { startupTransport = null; controls(); }
      return;
    }
    refreshTimer = setTimeout(() => { refreshTimer = null; pollModelRefresh(); }, 5000);
    refreshTimer.unref?.();
  }
  function modelRefreshSummary(account, previousCheckedAt) {
    const catalog = getSnapshot()?.cli_model_catalogs?.[account];
    if (!cliModelRows(getSnapshot(), account).length) return "The model list is still unavailable. Use the account default or a custom model ID.";
    return catalog.status === "available" && catalog.checked_at_ns > (previousCheckedAt ?? 0)
      ? "Model choices are ready." : "The previous model list was kept.";
  }
  async function showModelRefresh() {
    if (!active || !refreshJob) return;
    const name = CLI_ACCOUNT_NAMES[refreshTransport] || "Account";
    if (refreshJob.active) {
      modelRefreshNote.textContent = `${name}: ${refreshJob.message} You can keep using your current chat.`;
      controls(); scheduleModelRefresh(); return;
    }
    await refreshStatus();
    if (!active) return;
    modelRefreshNote.textContent = refreshJob.state === "completed"
      ? `${name} software check finished. ${modelRefreshSummary(refreshTransport, refreshCatalogCheckedAt)}`
      : refreshJob.state === "deferred" ? `${name} update could not start because another update is running. Keep using your current setup and try again when it finishes.`
      : `${name} update ${refreshJob.state}. ${refreshJob.message}`;
    controls();
  }
  async function pollModelRefresh() {
    if (!active || (!refreshJob?.active && !startupTransport)) return;
    const controller = new AbortController(); controllers.add(controller);
    try {
      const data = await runtimeUpdates.read(controller.signal);
      if (!active || controller.signal.aborted) return;
      if (startupTransport) {
        if (startupActive(data, startupTransport)) { scheduleModelRefresh(); return; }
        const account = startupTransport; startupTransport = null;
        await refreshStatus();
        if (!active || controller.signal.aborted) return;
        modelRefreshNote.textContent = `${CLI_ACCOUNT_NAMES[account]}'s update finished. ${modelRefreshSummary(account, startupCatalogCheckedAt)}`;
        controls(); return;
      }
      const job = data.jobs.jobs.find(row => row.job_id === refreshJob.job_id);
      if (!job) throw new Error("Missing account update record");
      refreshJob = job; await showModelRefresh();
    } catch { if (active) { modelRefreshNote.textContent = "Could not read account update progress. Its saved request remains in Settings > System > Runtime updates."; scheduleModelRefresh(); } }
    finally { controllers.delete(controller); }
  }
  function observeStartupUpdate(account) {
    startupTransport = account; refreshUntil = Date.now() + 630000;
    startupCatalogCheckedAt = getSnapshot()?.cli_model_catalogs?.[account]?.checked_at_ns;
    modelRefreshNote.textContent = `${CLI_ACCOUNT_NAMES[account]} is already updating. No second update was started. You can keep using your current chat.`;
    scheduleModelRefresh();
  }
  async function startModelRefresh() {
    if (!active || busy || externalBusy || pending || refreshJob?.active || startupTransport) return;
    const current = ++epoch;
    let admitted = false;
    modelRefreshNote.textContent = "Requesting an account software and model-list check…";
    const controller = new AbortController(); controllers.add(controller); busy = true; controls();
    try {
      if (!refreshPending) {
        const data = await runtimeUpdates.read(controller.signal);
        if (!active || current !== epoch || controller.signal.aborted) return;
        refreshTransport = transport.value;
        refreshCatalogCheckedAt = getSnapshot()?.cli_model_catalogs?.[refreshTransport]?.checked_at_ns;
        if (startupActive(data, refreshTransport)) {
          observeStartupUpdate(refreshTransport); return;
        }
        refreshPending = { operation_id: makeIdentity("account-models"), component_ids: [accountComponent(refreshTransport)], confirmed: true };
      }
      const job = await runtimeUpdates.request("runtime_cli_update", refreshPending, controller.signal);
      if (!active || current !== epoch || controller.signal.aborted) return;
      refreshJob = job; refreshPending = null; refreshUntil = Date.now() + 630000;
      admitted = true;
    } catch (error) { if (active && current === epoch && !controller.signal.aborted) {
      if (!refreshPending) modelRefreshNote.textContent = "Could not check whether an account update is already running. No update was requested. Try again, or open Settings > System > Runtime updates.";
      else if (error.status >= 400 && error.status < 500 && typeof error.code === "string" && !error.code.startsWith("ui.response_")) {
        refreshPending = null;
        modelRefreshNote.textContent = error.code === "components.update_busy"
          ? "Another runtime update is running. Keep using your current setup and try again when it finishes."
          : /history.*full/i.test(error.message) ? "Update history is full. Clear finished update records in Settings > System > Runtime updates, then try again. Installed software is kept."
          : `The account update was not accepted (${error.code}). Review Settings > System > Runtime updates before trying again.`;
      } else modelRefreshNote.textContent = "Update request outcome is unknown. Check the saved update request to confirm it; the same request is reused without starting a second update. You can keep editing your setup.";
    } }
    finally { controllers.delete(controller); if (current === epoch) { busy = false; if (active) controls(); } }
    if (admitted && active && refreshJob) await showModelRefresh();
  }
  async function cancelModelRefresh() {
    if (!active || busy || !refreshJob?.active) return;
    const current = ++epoch;
    let confirmed = false;
    const controller = new AbortController(); controllers.add(controller); busy = true; controls();
    modelRefreshNote.textContent = "Requesting cancellation of this account update…";
    try {
      const job = await runtimeUpdates.request("runtime_update_cancel", {job_id:refreshJob.job_id}, controller.signal);
      if (active && current === epoch && !controller.signal.aborted) { refreshJob = job; confirmed = true; }
    } catch { if (active) modelRefreshNote.textContent = "Cancellation is unconfirmed. Check the saved account update before starting another."; }
    finally { controllers.delete(controller); if (current === epoch) { busy = false; if (active) { controls(); scheduleModelRefresh(); } } }
    if (confirmed && active && current === epoch) await showModelRefresh();
  }
  function help(detail) {
    if (!active || busy || externalBusy || pending) return;
    if (prepareChat([GENERAL_HELP, detail].filter(Boolean).join("\n\n")) === false) { note.hidden = false; note.textContent = "Connect and start Rocko's primary chat first, then try guided setup again. Your current chat draft was not replaced."; }
  }
  function catalog(previous = reasoning.value) {
    const value = getSnapshot()?.cli_model_catalogs?.[transport.value];
    const models = needsAccountSoftware() ? [] : cliModelRows(getSnapshot(), transport.value);
    const chosen = models.find(row => row.model === cliModel.value);
    // Rocko pins its Claude default to Sonnet. Other CLIs choose their own defaults.
    const model = chosen || (transport.value === "claude_agent_sdk" && cliModel.value === "configured-default"
      ? models.find(row => row.model === "sonnet")
        || models.find(row => row.model === "default" && /\(claude-sonnet-[\w.-]+\)$/.test(row.display_name))
      : null);
    const savedModel = savedAccount()?.model;
    advertised.replaceChildren(); option(advertised, "configured-default", transport.value === "claude_agent_sdk" ? "Agent Rocko default (Sonnet)" : "Use account default");
    for (const row of models) option(advertised, row.model, row.display_name || row.model);
    if (savedModel && savedModel !== "configured-default" && !models.some(row => row.model === savedModel)) {
      option(advertised, savedModel, `${savedModel} (saved)`);
    }
    const listed = chosen || cliModel.value === "configured-default" || cliModel.value === savedModel;
    option(advertised, "__custom", listed ? "Enter another model ID…" : `Custom model: ${cliModel.value}`);
    advertised.value = listed ? cliModel.value : "__custom";
    const names = { minimal: "Minimal", low: "Low", medium: "Medium", high: "High", xhigh: "Extra high", max: "Maximum", ultra: "Ultra" };
    const reportedDefault = names[model?.default_reasoning_effort];
    reasoning.replaceChildren(); option(reasoning, "", transport.value === "claude_agent_sdk" ? "Default (Medium)" : reportedDefault ? `Default (${reportedDefault})` : "Default (provider decides)");
    const allowed = new Set(cliReasoningLevels(transport.value));
    const efforts = cliReasoningLevels(transport.value, model);
    const labels = { minimal: "Minimal", low: "Low (faster)", medium: "Medium (balanced)", high: "High (thorough)", xhigh: "Extra high", max: "Maximum", ultra: "Ultra" };
    for (const effort of efforts) option(reasoning, effort, labels[effort] || effort);
    if (previous && allowed.has(previous) && !efforts.includes(previous)) option(reasoning, previous, `${previous} (saved choice; support unverified)`);
    reasoning.value = allowed.has(previous) ? previous : "";
    const name = CLI_ACCOUNT_NAMES[transport.value];
    reasoningHelp.textContent = needsAccountSoftware() ? "Model-specific reasoning choices are available after step 1."
      : model?.reasoning_supported === false ? "This model does not offer an adjustable reasoning level."
      : model?.reasoning_efforts.some(level => allowed.has(level)) ? "Higher levels can take longer. These choices come from the model's reported support."
      : cliModel.value === "configured-default" && transport.value !== "claude_agent_sdk"
        ? `Reasoning support depends on the model your ${name} account uses. Choose Default if unsure.`
        : `Levels accepted by ${name}. The model's supported levels are unavailable. Choose Default if unsure.`;
    metadata.textContent = `${name}${value?.cli_version ? ` ${value.cli_version}` : ""}: ${models.length
      ? `${models.length} model choices from the installed version${value.status === "stale" ? " (list not refreshed)" : ""}. Account access is checked when you chat.${models.some(row => row.recommended) ? "" : " No recommendation data from " + name + "."}`
      : "The model list is unavailable. Use the default now, enter an ID in Advanced, or use the software and model-list update below."}`;
  }
  function validOrigin() {
    const value = lmOrigin.value.trim(); let url;
    try { url = new URL(value); } catch { throw new Error("Enter the LM Studio server address."); }
    if (value.length > 2048 || /\s/.test(value) || !["http:", "https:"].includes(url.protocol) || url.username || url.password || !["", "/"].includes(url.pathname) || url.search || url.hash || url.port === "0") throw new Error("Use the server address without credentials, /v1, query or fragment.");
    return value.replace(/\/$/, "");
  }
  async function saveSettings(kind) {
    if (!active || busy || externalBusy || (pending && pending.kind !== kind)) return;
    const snapshot = getSnapshot(); if (!snapshot?.available) return;
    if (!pending) {
      if (kind === "cli" && currentChatModel()) return;
      try {
        const settings = structuredClone(snapshot.harness.saved.settings);
        if (kind === "cli") {
          const model = cliModel.value.trim(), contextTokens = Number(tokens.value);
          if (!model || model.length > 512 || /[\u0000-\u001f\u007f]/.test(model)) throw new Error("Enter a valid model ID or configured-default.");
          if (!Number.isSafeInteger(contextTokens) || contextTokens < 512 || contextTokens > 2097152) throw new Error("CLI context must be a whole number from 512 to 2097152.");
          const previous = settings.cli.worker?.transport === transport.value ? settings.cli.worker : {};
          settings.cli.worker = { ...previous, transport: transport.value, model, reasoning_effort: reasoning.value, context_tokens: contextTokens, capacity: previous.capacity || 1 };
          settings.primary_route_ref = null; delete settings.primary_local_setup;
          const provider = PROVIDERS[transport.value], needed = Math.max(2, (settings.background_slots ?? 1) + 1);
          settings.provider_limits[provider] = Math.max(needed, settings.provider_limits[provider] || 0, snapshot.provider_limits[provider] || 0);
        } else if (kind === "local") {
          const selected = localSetups.find(row => row.name === localSetup.value);
          if (!selected) throw new Error("Choose a saved local model setup first.");
          settings.primary_local_setup = structuredClone(selected.configuration);
          settings.primary_route_ref = null; delete settings.cli.worker;
          const needed = Math.max(2, (settings.background_slots ?? 1) + 1);
          settings.provider_limits["agent-rocko-local"] = Math.max(needed, settings.provider_limits["agent-rocko-local"] || 0, snapshot.provider_limits["agent-rocko-local"] || 0);
        } else {
          const endpoint = validOrigin(), bridge = lmWindowsPython();
          if (bridge.length > 4096 || /[\u0000-\u001f\u007f]/.test(bridge) || (bridge && (!bridge.startsWith("/") || !bridge.toLowerCase().endsWith(".exe") || bridge.includes("\\") || bridge.split("/").includes("..") || !["127.0.0.1", "localhost"].includes(new URL(endpoint).hostname)))) throw new Error("The Windows bridge needs an absolute WSL path to Python.exe and a loopback server URL.");
          settings.lm_studio = { endpoint, windows_python: bridge };
        }
        pending = { kind, body: { action: "endpoints.harness_save", settings, expected_revision: snapshot.harness.saved.revision, command_id: makeIdentity(`connect-${kind}`) } };
      } catch (error) { note.textContent = error.message; return; }
    }
    const current = ++epoch; busy = true; controls();
    let refresh = false;
    try {
      const result = await invoke("/models/fleet", { method: "POST", body: pending.body, readOnly: false });
      if (!active || current !== epoch) return;
      if (result?.schema_version !== 1 || result.saved?.revision !== pending.body.expected_revision + 1 || !same(result.saved.settings, pending.body.settings)) throw new Error("invalid receipt");
      pending = null; refresh = true;
      waitingKind = (result.primary_apply_mode ?? result.apply_mode) === "when_idle" ? kind : null;
      note.textContent = primarySaveMessage(result, kind);
      if (result.chat_window_caution) note.textContent += " " + result.chat_window_caution;
    } catch (error) {
      if (!active || current !== epoch) return;
      if (error.code === "models.endpoints.chat_window") {
        pending = null; note.textContent = error.message;
      } else if (["models.endpoints.invalid_request", "models.endpoints.conflict", "models.endpoints.cancelled"].includes(error.code)) {
        pending = null; refresh = true; note.textContent = "This settings save was refused. Refresh and review the current settings before trying again.";
      } else note.textContent = "The save result is unknown. Check save safely checks the same request without starting a model.";
    } finally {
      if (current === epoch) { busy = false; controls(); if (refresh) await refreshStatus(); }
    }
  }
  async function inspectLocalSetups() {
    if (!active || busy || externalBusy || pending) return;
    const current = ++epoch; busy = true; controls();
    try {
      const result = await invoke("/models/fleet", { method: "POST", body: { action: "load_presets" }, readOnly: true });
      if (!active || current !== epoch) return;
      if (result?.schema_version !== 1 || !Array.isArray(result.presets) || result.presets.length > 64 || result.presets.some(row => typeof row.name !== "string" || !row.name || row.name.length > 64 || !row.configuration || typeof row.configuration !== "object" || Array.isArray(row.configuration))) throw new Error("Saved local setups are invalid.");
      localSetups = structuredClone(result.presets);
      localSetup.replaceChildren(); option(localSetup, "", "Choose a saved load setup");
      for (const row of localSetups) option(localSetup, row.name, row.name);
      localSetup.value = "";
      note.textContent = localSetups.length ? "Choose a setup to save for Chat. Review its resource needs in Models > Load before loading it." : "No saved local setups. In Models > Load, configure your model and save the load setup first.";
    } catch (error) {
      if (active && current === epoch) note.textContent = error.message || "Saved local setups are unavailable.";
    } finally {
      if (active && current === epoch) { busy = false; controls(); }
    }
  }
  localSetup.addEventListener("change", controls);
  async function inspectHost() {
    if (!active || busy || externalBusy || pending) return;
    const current = ++epoch; busy = true; controls();
    hostNote.textContent = "Checking CPU, RAM and visible NVIDIA capacity..."; gpuDetails.replaceChildren();
    try {
      const result = await invoke("/resources?action=hardware", { method: "GET", readOnly: true });
      const { host, gpu } = readSetupHardware(result);
      if (!active || current !== epoch) return;
      const gib = bytes => (bytes / 1073741824).toFixed(1);
      if (host.state !== "available") hostNote.textContent = "CPU and RAM observations are unavailable. Rocko needs current resource information before recommending a load.";
      else {
        hostNote.textContent = `App environment: ${host.logical_cpu_count} logical CPUs; ${gib(host.ram_available_bytes)} GiB RAM available of ${gib(host.ram_total_bytes)} GiB.`;
      }
      gpuDetails.replaceChildren();
      const headroom = result.headroom;
      if (headroom?.state === "available" && headroom.advisory_only === true && headroom.requires_admission_recheck === true && Number.isFinite(headroom.cpu_busy_fraction) && headroom.cpu_busy_fraction >= 0 && headroom.cpu_busy_fraction <= 1 && Number.isSafeInteger(headroom.ram_headroom_bytes) && headroom.ram_headroom_bytes >= 0 && ["windows", "linux"].includes(headroom.cpu_limiting_domain) && ["windows", "linux", "cgroup"].includes(headroom.ram_limiting_domain) && ["defer_new_batch", "check_job_reservations"].includes(headroom.suggested_action)) {
        const domain = name => name === "windows" ? "Windows" : name === "cgroup" ? "Linux cgroup" : "Linux";
        gpuDetails.append(el("p", "creator-help", `Current system headroom: ${gib(headroom.ram_headroom_bytes)} GiB RAM after reserve (${domain(headroom.ram_limiting_domain)}); ${domain(headroom.cpu_limiting_domain)} CPU ${Math.round(headroom.cpu_busy_fraction * 100)}% busy.`));
        gpuDetails.append(el("p", "creator-help", headroom.suggested_action === "defer_new_batch" ? "Heavy jobs should wait for system pressure to ease. Cleanup remains available." : "Each job still needs a fresh resource check and reservation. Available capacity determines concurrency."));
        const bytes = value => Number.isSafeInteger(value) && value >= 0;
        for (const row of Array.isArray(headroom.domains) ? headroom.domains.slice(0, 3) : []) {
          if (!["windows", "linux", "cgroup"].includes(row.domain) || !bytes(row.ram_total_bytes) || !bytes(row.ram_available_bytes) || !bytes(row.margin_bytes) || row.ram_available_bytes > row.ram_total_bytes) continue;
          gpuDetails.append(el("p", "creator-help", `${domain(row.domain)}: ${gib(row.ram_available_bytes)} GiB ${row.domain === "cgroup" ? "allocation room" : "physical RAM available"}; ${gib(row.margin_bytes)} GiB kept for system headroom.`));
          const memory = row.memory_details || {};
          if (row.domain === "windows" && bytes(memory.commit_limit_bytes) && bytes(memory.commit_used_bytes) && memory.commit_used_bytes <= memory.commit_limit_bytes) gpuDetails.append(el("p", "creator-help", `Windows commit: ${gib(memory.commit_used_bytes)} / ${gib(memory.commit_limit_bytes)} GiB. This includes pagefile-backed capacity; it is not additional RAM.`));
          if (row.domain === "linux" && bytes(memory.swap_total_bytes) && bytes(memory.swap_used_bytes) && memory.swap_used_bytes <= memory.swap_total_bytes) gpuDetails.append(el("p", "creator-help", `Linux swap: ${gib(memory.swap_used_bytes)} / ${gib(memory.swap_total_bytes)} GiB. Disk-backed memory can slow active workloads.`));
        }
        gpuDetails.append(el("p", "creator-help", "Available RAM already accounts for reclaimable cache. Do not add cache, pagefile or swap to the model's RAM budget."));
        const limit = headroom.allocation_limits;
        if (limit?.state === "available" && limit.source === "cgroup_v2_and_affinity" && bytes(limit.cpu_capacity_millicores)) gpuDetails.append(el("p", "creator-help", `Linux CPU ceiling: ${(limit.cpu_capacity_millicores / 1000).toFixed(1)} cores after affinity and cgroup quotas. Host CPU utilization is measured separately.`));
        const accounting = result.reservation_accounting;
        if (accounting?.state === "available" && accounting.advisory_only === true && Array.isArray(accounting.dimensions)) {
          for (const row of accounting.dimensions.slice(0, 2)) {
            if (!["ram_bytes", "cpu_millicores"].includes(row.resource) || ![row.configured_total, row.interactive_reserve, row.recovery_reserve, row.batch_limit, row.batch_reserved, row.batch_remaining].every(bytes)) continue;
            const format = value => row.resource === "ram_bytes" ? `${gib(value)} GiB` : `${(value / 1000).toFixed(1)} CPU cores`;
            gpuDetails.append(el("p", "creator-help", `Agent Rocko ${row.resource === "ram_bytes" ? "RAM" : "CPU"} budget: ${format(row.configured_total)} total; ${format(row.interactive_reserve)} interactive; ${format(row.recovery_reserve)} recovery; ${format(row.batch_reserved)} batch reserved; ${format(row.batch_remaining)} batch remaining.`));
          }
          gpuDetails.append(el("p", "creator-help", "Scheduling reservations are separate from measured memory use. A load must fit both the remaining budget and current system headroom; these are separate ceilings."));
        }
      } else {
        const reason = headroom?.reason === "query_busy" ? " Another resource check is running; try again." : headroom?.reason === "insufficient_probe_time" ? " This request had too little time left for the check; try again." : " The system did not provide a fresh reading.";
        gpuDetails.append(el("p", "creator-help", `Live system headroom is unavailable.${reason} Free memory alone does not establish safe concurrency; starting work still requires admission.`));
      }
      if (gpu.state === "available" && gpu.devices.length) {
        for (const device of gpu.devices) gpuDetails.append(el("p", "creator-help", `${device.name}: ${gib(device.vram_free_bytes)} GiB VRAM free of ${gib(device.vram_total_bytes)} GiB.`));
        gpuDetails.append(el("p", "creator-help", "Observed NVIDIA capacity now; active workloads can change it. These values are not a reserved model budget. Other GPU vendors were not inspected."));
      } else gpuDetails.append(el("p", "creator-help", gpu.state === "available" ? "No visible NVIDIA GPUs were reported. This does not rule out other GPUs." : `GPU capacity is unavailable (${gpu.reason}). No GPU capacity or absence has been assumed.`));
      note.textContent = "Hardware snapshot read. No CUDA context, model load or download was started.";
    } catch { if (active && current === epoch) { hostNote.textContent = "No current hardware snapshot is available."; note.textContent = "Hardware could not be checked. No CPU or GPU capacity has been assumed."; } }
    finally { if (current === epoch) { busy = false; controls(); } }
  }
  function validateJob(value) {
    if (!value || typeof value.job_id !== "string" || value.job_id.length > 128 || value.role !== authProfile.value || !["starting", "waiting", "running", "completed", "failed", "cancelled", "timeout"].includes(value.phase) || typeof value.requires_code !== "boolean" || typeof value.detail !== "string" || value.detail.length > 2048 || (value.device_code !== null && (typeof value.device_code !== "string" || value.device_code.length > 128))) throw new Error("invalid sign-in status");
    if (value.sign_in_url !== null) {
      const url = new URL(value.sign_in_url);
      const devicePage = { codex_cli: "auth.openai.com/codex/device", grok_cli: "accounts.x.ai/oauth2/device" }[transport.value];
      const official = devicePage ? !url.hash && url.hostname + url.pathname.replace(/\/$/, "") === devicePage
        : transport.value === "antigravity_cli" ? !url.hash && url.hostname === "accounts.google.com" && url.pathname === "/o/oauth2/auth"
        : ["claude.ai", "claude.com", "platform.claude.com"].includes(url.hostname);
      if (url.protocol !== "https:" || url.username || url.password || (url.port && url.port !== "443") || !official || value.sign_in_url.length > 8192) throw new Error("invalid official sign-in URL");
    }
    if (value.seconds_remaining !== undefined && (!Number.isSafeInteger(value.seconds_remaining) || value.seconds_remaining < 0)) throw new Error("invalid sign-in countdown");
    return value;
  }
  function adoptAuthJob(next, started = false) {
    const previous = authJob;
    const replaced = previous?.job_id !== next?.job_id;
    const changed = replaced || previous?.phase !== next?.phase || previous?.requires_code !== next?.requires_code;
    if (replaced || (authActive(previous) && !authActive(next)) || (previous?.requires_code && !next?.requires_code)) clearAuthCode();
    if (replaced) {
      authFinishedNow = false; authOpenedUrl = null;
      if (!started) closeAuthPopup();
    }
    if (changed) authFeedback = !next && authActive(previous) ? AUTH_MISSING : "";
    if (next?.phase === "completed" && (started || (!replaced && authActive(previous)))) authFinishedNow = true;
    authJob = next;
    if (next?.seconds_remaining !== undefined && authActive(next)) {
      authDeadline = (documentRef.defaultView?.performance ?? globalThis.performance).now() + next.seconds_remaining * 1000;
    } else if (!authActive(next) || replaced) authDeadline = null;
  }
  function applyAuthStatus(result) {
    if (result?.schema_version !== 1 || typeof result.available !== "boolean") throw new Error("invalid sign-in status");
    if (!result.available) return false;
    if (!Array.isArray(result.providers) || result.providers.length > 4) throw new Error("invalid providers");
    const provider = result.providers.find(row => row.transport === transport.value);
    if (!provider || typeof provider.installed !== "boolean" || !Array.isArray(provider.jobs) || provider.jobs.length > 16) throw new Error("invalid provider status");
    const jobs = provider.jobs.filter(row => row.role === authProfile.value);
    adoptAuthJob(jobs.length ? validateJob(jobs[jobs.length - 1]) : null);
    authProvider = provider;
    return true;
  }
  function labelAuthLink() {
    authLink.textContent = authOpenedUrl && authOpenedUrl === authJob?.sign_in_url
      ? "Open the sign-in page again" : "1. Open the sign-in page";
  }
  function closeAuthPopup() {
    try { authPopup?.close(); } catch { /* The browser already closed the reserved tab. */ }
    authPopup = null;
  }
  function reserveAuthPopup() {
    try {
      authPopup = documentRef.defaultView?.open("about:blank", "_blank");
      if (authPopup) authPopup.opener = null;
    } catch { closeAuthPopup(); }
  }
  function updateAuthJob() {
    if (authActive() && !authCheckAgain && !needsAccountSoftware() && authJob.phase !== "running" && authJob.sign_in_url) {
      authLink.href = authJob.sign_in_url;
      if (authPopup) {
        try {
          if (!authPopup.closed) {
            authPopup.location.replace(authJob.sign_in_url);
            authOpenedUrl = authJob.sign_in_url;
          }
          authPopup = null;
        } catch { closeAuthPopup(); }
      }
    } else {
      authLink.removeAttribute?.("href");
      if (!authActive() || authCheckAgain) closeAuthPopup();
    }
    labelAuthLink();
  }
  async function readSavedAuth({ poll = false, manual = false, afterSubmit = false } = {}) {
    if (!active || busy || !draftLoaded || selectedPath !== "cli" || !getSnapshot()?.available) return;
    const account = transport.value, profile = authProfile.value, actionEpoch = epoch;
    if (authReading?.account === account && authReading.profile === profile && authReading.epoch === actionEpoch
        && (!manual || authReading.manual)) return;
    const read = { account, profile, epoch: actionEpoch, manual };
    authReading = read;
    const current = () => active && selectedPath === "cli" && authReading === read && actionEpoch === epoch
      && transport.value === account && authProfile.value === profile;
    const previousJob = authJob?.job_id;
    try {
      const result = await invoke("/models/fleet", { method: "POST", body: { action: "cli.auth.status" }, readOnly: true });
      if (!current()) return;
      const wasMissing = needsAccountSoftware();
      const previousFeedback = authFeedback;
      if (!applyAuthStatus(result)) throw new Error("sign-in status unavailable");
      if ((authNeedsRefresh || (manual && authFeedback === AUTH_LOST)) && authFeedback === previousFeedback) authFeedback = "";
      authNeedsRefresh = false; authCheckAgain = false;
      if (afterSubmit && authJob?.job_id === previousJob && authJob?.requires_code) {
        authFeedback = "The connection was lost while submitting the code. Try again.";
      }
      if (wasMissing !== needsAccountSoftware()) catalog();
      updateAuthJob(); controls();
      if (poll || authProvider.installed || startupTransport || refreshPending || refreshJob?.active) return;
      const controller = new AbortController(); controllers.add(controller);
      try {
        const data = await runtimeUpdates.read(controller.signal);
        if (current() && startupActive(data, transport.value)) {
          observeStartupUpdate(transport.value); controls();
        }
      } catch { /* Account status is already available. */ }
      finally { controllers.delete(controller); }
    } catch {
      if (current()) {
        const remaining = authRemaining();
        if (authActive() && remaining !== null && remaining <= 0) {
          if (!authCheckAgain) clearAuthCode();
          authCheckAgain = true; updateAuthJob(); controls();
        } else if (manual || afterSubmit) {
          authFeedback = AUTH_LOST; controls();
        }
      }
    }
    finally {
      if (authReading === read) { authReading = null; scheduleAuthRefresh(); }
    }
  }
  async function authAction(kind) {
    if (!active || busy || externalBusy || pending) return;
    let body;
    if (kind === "start") {
      if (otherProfileAttempt()) return;
      body = { action: "cli.auth.start", transport: transport.value, role: authProfile.value, confirmed: true };
      authOpenedUrl = null;
      closeAuthPopup(); reserveAuthPopup();
    }
    else {
      if (!authJob) return;
      body = { action: `cli.auth.${kind}`, job_id: authJob.job_id };
      if (kind === "complete") {
        if (!authActive() || !authJob.requires_code || authCheckAgain || needsAccountSoftware()) return;
        if (authCodeJob !== authJob.job_id || !authCode.value.trim()) {
          authFeedback = "Paste the code from this attempt before submitting."; controls(); return;
        }
        body.job_id = authCodeJob;
        body.code = authCode.value.trim();
      } else {
        clearAuthCode(); closeAuthPopup();
      }
    }
    authFeedback = "";
    const current = ++epoch; busy = true; controls();
    let reconcile = false;
    try {
      const request = invoke("/models/fleet", { method: "POST", body, readOnly: false });
      if (kind === "complete") clearAuthCode();
      const result = await request;
      if (!active || current !== epoch) return;
      if (result?.schema_version !== 1) throw new Error("invalid sign-in result");
      const job = validateJob(result.job);
      if (kind !== "start" && job.job_id !== body.job_id) throw new Error("sign-in result belongs to another attempt");
      const otherJobs = (authProvider?.jobs || []).filter(saved => saved.role !== job.role);
      authProvider = { ...authProvider, transport: transport.value, jobs: [...otherJobs, job] };
      adoptAuthJob(job, kind === "start");
      authNeedsRefresh = false; authCheckAgain = false;
      updateAuthJob();
    } catch (error) {
      if (!active || current !== epoch) return;
      if (kind === "complete") {
        if (error?.code === "models.cli_auth.code_invalid") {
          authFeedback = "Paste the complete sign-in code without spaces or line breaks.";
        } else if (error?.code === "models.cli_auth.attempt_unavailable") {
          adoptAuthJob(null); authFeedback = AUTH_MISSING; updateAuthJob();
        } else {
          reconcile = true;
        }
      } else {
        if (kind === "start") closeAuthPopup();
        authNeedsRefresh = true;
        authFeedback = "Could not confirm sign-in. Use Check saved sign-in status before trying again.";
      }
    } finally {
      if (Object.hasOwn(body, "code")) body.code = "";
      if (current === epoch) { busy = false; controls(); }
    }
    if (reconcile) readSavedAuth({ poll: true, afterSubmit: true });
  }
  function scheduleAuthRefresh() {
    if (authTimer !== null) { clearTimeout(authTimer); authTimer = null; }
    if (!active || busy || authReading || selectedPath !== "cli" || (!authActive() && !otherProfileAttempt())) return;
    authTimer = setTimeout(() => {
      authTimer = null;
      readSavedAuth({ poll: true });
    }, 5000);
    authTimer.unref?.();
  }
  function scheduleAuthCountdown() {
    if (authCountdown !== null) { clearTimeout(authCountdown); authCountdown = null; }
    const remaining = authRemaining();
    authTime.hidden = !active || selectedPath !== "cli" || !authActive() || authCheckAgain || needsAccountSoftware() || remaining === null;
    if (authTime.hidden) return;
    if (remaining <= 0) { authTime.textContent = "Checking sign-in status…"; return; }
    const seconds = Math.ceil(remaining / 1000), minutes = Math.floor(seconds / 60), rest = seconds % 60;
    const time = minutes ? `${minutes} minute${minutes === 1 ? "" : "s"} and ` : "";
    authTime.textContent = `Time left: ${time}${rest} second${rest === 1 ? "" : "s"}.`;
    const pageLate = authPageLate();
    authCountdown = setTimeout(() => {
      authCountdown = null;
      if (!pageLate && authPageLate()) controls(); else scheduleAuthCountdown();
      if (authRemaining() <= 0) readSavedAuth({ poll: true });
    }, remaining % 1000 || 1000);
    authCountdown.unref?.();
  }
  function clearAuthSelection(accountChanged = false) {
    if (authProvider?.transport !== transport.value) authProvider = null;
    adoptAuthJob(null); authNeedsRefresh = false; authCheckAgain = false; authFeedback = ""; clearAuthCode();
    closeAuthPopup(); updateAuthJob();
    if (accountChanged) loadAccountDraft();
    controls(); readSavedAuth();
  }
  function loadAccountDraft() {
    const worker = savedAccount();
    cliModel.value = worker?.model ?? "configured-default";
    tokens.value = String(worker?.context_tokens ?? CLI_DEFAULT_BUDGET);
    catalog(worker?.reasoning_effort ?? "");
  }
  transport.addEventListener("change", () => clearAuthSelection(true));
  authProfile.addEventListener("change", () => clearAuthSelection());
  function refreshVisibleAuth() {
    if (documentRef.visibilityState === "visible") readSavedAuth();
  }
  documentRef.addEventListener?.("visibilitychange", refreshVisibleAuth);
  cliModel.addEventListener("input", () => { catalog(); controls(); });
  tokens.addEventListener("input", controls);
  reasoning.addEventListener("change", controls);
  advertised.addEventListener("change", () => {
    if (advertised.value === "__custom") { cliAdvanced.open = true; cliModel.focus?.(); return; }
    if (advertised.value) {
      cliModel.value = advertised.value;
      const chosen = cliModelRows(getSnapshot(), transport.value).find(row => row.model === cliModel.value);
      if (chosen?.reasoning_supported === false) reasoning.value = "";
      catalog(); controls();
    }
  });
  return {
    setExternalBusy(value) { if (externalBusy !== Boolean(value)) { externalBusy = Boolean(value); controls(); } },
    setPath(path) {
      const changed = selectedPath !== path;
      selectedPath = path;
      if (path !== "cli") { clearAuthCode(); authFinishedNow = false; closeAuthPopup(); }
      controls();
      if (changed && !externalBusy) readSavedAuth();
    },
    setSnapshot() {
      const primary = getSnapshot()?.harness?.primary;
      if (note.textContent.startsWith(waitingForPrimary) && primary?.apply_mode !== "when_idle") {
        const appliedKind = waitingKind ?? selectedPath;
        waitingKind = null;
        note.textContent = primarySaveMessage({primary_apply_mode: primary?.apply_mode, primary_apply_reason: primary?.apply_reason, installation_message: primary?.installation_message}, appliedKind);
      }
      const settings = getSnapshot()?.harness?.saved?.settings;
      if (settings && !draftLoaded) {
        draftLoaded = true;
        if (settings.cli.worker) transport.value = settings.cli.worker.transport;
        loadAccountDraft();
        if (settings.lm_studio) { lmOrigin.value = settings.lm_studio.endpoint; lmBridge.value = settings.lm_studio.windows_python; }
      } else catalog();
      controls();
      if (!authActive()) readSavedAuth();
      if (advertised.value === "__custom") cliAdvanced.open = true;
    },
    suspend() { active = false; epoch += 1; busy = false; clearAuthCode(); closeAuthPopup(); if (refreshTimer !== null) clearTimeout(refreshTimer); for (const controller of controllers) controller.abort(); controls(); },
    resume() { active = true; readSavedAuth(); controls(); scheduleModelRefresh(); },
    dispose() { active = false; epoch += 1; clearAuthCode(); closeAuthPopup(); documentRef.removeEventListener?.("visibilitychange", refreshVisibleAuth); if (authTimer !== null) clearTimeout(authTimer); if (authCountdown !== null) clearTimeout(authCountdown); if (refreshTimer !== null) clearTimeout(refreshTimer); for (const controller of controllers) controller.abort(); },
  };
}
