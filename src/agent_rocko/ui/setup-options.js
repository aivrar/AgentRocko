"use strict";

import { readSetupHardware } from "./setup-hardware.js";
import { createRuntimeUpdateClient } from "./runtime-update-client.js";

const PROVIDERS = { codex_cli: "openai.codex-cli", grok_cli: "xai.grok-cli", claude_agent_sdk: "anthropic.claude-sdk" };
export const CLI_ACCOUNT_NAMES = { codex_cli: "Codex", grok_cli: "Grok", claude_agent_sdk: "Claude" };
export function cliModelRows(snapshot, transport) {
  const rows = snapshot?.cli_model_catalogs?.[transport]?.models;
  return (Array.isArray(rows) ? rows : []).slice(0, 64)
    .filter(row => typeof row.model === "string" && row.model.length <= 512 && Array.isArray(row.reasoning_efforts));
}
export function cliReasoningLevels(transport, model) {
  if (model?.reasoning_supported === false) return [];
  const allowed = transport === "codex_cli" ? ["minimal", "low", "medium", "high", "xhigh", "max", "ultra"]
    : transport === "claude_agent_sdk" ? ["low", "medium", "high", "xhigh", "max"] : ["low", "medium", "high", "xhigh"];
  const reported = Array.isArray(model?.reasoning_efforts) ? model.reasoning_efforts.filter(item => allowed.includes(item)) : [];
  return reported.length ? reported : allowed;
}
const GENERAL_HELP = "Inspect your current self-model, saved connections, available components and actual host resources using your read-only tools. Help me choose the next useful setup step for chat, workers and independent review. Explain missing information and resource limits. Use saved credentials when available and offer the connection form if a key is needed. Do not install, download, build or change settings until we agree on a specific reviewed step.";

export function createSetupOptions({ container, documentRef, applicationClient, makeIdentity, getSnapshot, refreshStatus, onBusy, same, navigate, prepareChat, useLocalEndpoint }) {
  let active = true, busy = false, pending = null, selectedPath = "api", epoch = 0, draftLoaded = false, authProvider = null, authJob = null;
  let authTimer = null, authPollJob = null, authPollUntil = 0;
  let authNeedsRefresh = false;
  let externalBusy = false, localSetups = [];
  const runtimeUpdates = createRuntimeUpdateClient(applicationClient);
  let refreshJob = null, refreshPending = null, refreshTransport = null, refreshTimer = null, refreshUntil = 0, startupTransport = null;
  const accountComponent = transport => ({codex_cli:"cli.codex",grok_cli:"cli.grok",claude_agent_sdk:"cli.claude"}[transport]);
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
  cliPanel.append(el("h3", "", "Use your AI account"), el("p", "creator-help", "1. Choose an account and model. 2. Sign in if needed. 3. Use this model, then open Chat. No model download or GPU is needed."));
  const transport = field(cliForm, "AI account", "select", "codex_cli", "Uses Agent Rocko's account sign-in. Optional account software can be installed below.");
  for (const [value, label] of Object.entries(CLI_ACCOUNT_NAMES)) option(transport, value, label);
  transport.value = "codex_cli";
  const advertised = field(cliForm, "Model", "select", "configured-default", "Choose a model from the installed account software. Your plan determines access; a chat reply confirms it.");
  const reasoning = field(cliForm, "Reasoning level", "select", "", "Default is a good starting point. Higher levels can take longer; support depends on the model.");
  const reasoningHelp = reasoning.parentNode.children[2];
  const cliAdvanced = el("details", "creator-advanced cli-setup-advanced");
  cliAdvanced.append(el("summary", "", "Advanced: custom model and context"));
  const advancedForm = el("div", "creator-form-grid two"); cliAdvanced.append(advancedForm);
  const cliModel = field(advancedForm, "Custom model ID", "text", "configured-default", "Choose a model above or enter its ID here. Use configured-default to keep the existing CLI default."); cliModel.maxLength = 512;
  const tokens = field(advancedForm, "Context budget (tokens)", "number", "32768", "Agent Rocko request budget. The CLI adds its own instructions; keep headroom within the model limit."); tokens.min = "512"; tokens.max = "2097152"; tokens.step = "1";
  const metadata = el("p", "creator-help");
  const quickModelRefresh = el("div", "models-runtime-stack");
  const modelRefreshBox = el("div", "models-runtime-stack");
  const modelRefreshNote = el("p", "creator-help"); modelRefreshNote.setAttribute("role", "status");
  const modelRefreshProgress = el("progress"); modelRefreshProgress.setAttribute("aria-label", "Updating account software and model list"); modelRefreshProgress.hidden = true;
  const refreshModels = button("Update account software and model list", startModelRefresh);
  const cancelRefresh = button("Cancel account update", cancelModelRefresh); cancelRefresh.hidden = true;
  modelRefreshBox.append(el("p", "creator-help", "Checks the selected account's software and model list. It may download an update; download size is unknown until checked. Your sign-in, chosen model and running chat are kept."), refreshModels, cancelRefresh, modelRefreshProgress, modelRefreshNote);
  cliAdvanced.append(modelRefreshBox);
  const cliSave = button("Use this model for chat", () => saveSettings("cli")); cliSave.className = "button primary";
  const cliActions = el("div", "creator-actions");
  const installAccount = button("Install account software", startModelRefresh);
  cliActions.append(cliSave, installAccount);
  cliPanel.append(cliForm, metadata, quickModelRefresh, cliAdvanced);
  const authPanel = el("section", "models-runtime-stack"); cliPanel.append(authPanel);
  const authNote = el("p", "creator-help", "Already signed in? Keep that login. Otherwise, sign in below. Your first chat reply checks model access.");
  const authProfile = field(advancedForm, "Sign-in profile", "select", "worker", "Primary is for your chat account. Review is a separate sign-in profile where supported.");
  option(authProfile, "worker", "Primary"); option(authProfile, "reviewer", "Review"); authProfile.value = "worker";
  const authScopeNote = el("p", "creator-help", "Codex and Grok use separate Primary and Review sign-in profiles.");
  const authLink = el("a", "button secondary", "Open official sign-in"); authLink.target = "_blank"; authLink.rel = "noopener noreferrer"; authLink.hidden = true;
  const authCode = field(authPanel, "Sign-in authorization code", "password", "", "Only paste a code returned by this sign-in attempt. It is sent directly to the portable CLI and cleared immediately."); authCode.autocomplete = "off"; authCode.spellcheck = false; authCode.maxLength = 4096; authCode.parentNode.hidden = true;
  const authStart = button("Sign in", () => authAction("start"));
  const authRefresh = button("Refresh sign-in", () => authAction("status"));
  const authComplete = button("Submit authorization code", () => authAction("complete"));
  const authCancel = button("Cancel sign-in", () => authAction("cancel"));
  const authActions = el("div", "creator-actions"); authActions.append(authStart, authRefresh, authLink, authComplete, authCancel);
  cliAdvanced.append(authScopeNote);
  authPanel.append(authNote, authActions);
  cliPanel.append(cliActions);

  const lmPanel = el("section", "models-runtime-stack"), lmForm = el("div", "creator-form-grid two");
  lmPanel.append(el("h3", "", "Connect LM Studio"), el("p", "creator-help", "Rocko's LM Studio SDK support manages model loading and unloading; inference uses the server API. LM Studio itself must be installed and its server running."));
  const lmOrigin = field(lmForm, "LM Studio server URL", "url", "http://127.0.0.1:1234", "Use the server address without /v1."); lmOrigin.maxLength = 2048;
  const lmBridge = field(lmForm, "Windows Python path", "text", "", "Optional WSL bridge to LM Studio on Windows: /mnt/c/.../python.exe. Leave blank when directly reachable."); lmBridge.maxLength = 4096;
  const lmSave = button("Save LM Studio connection", () => saveSettings("lmstudio"));
  const lmActions = el("div", "creator-actions");
  lmActions.append(lmSave, button("Open LM Studio controls", () => navigate("models", "lmstudio")), button("Use its API for chat", () => {
    try { useLocalEndpoint(validOrigin(), lmBridge.value.trim()); } catch (error) { note.textContent = error.message; }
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

  function controls() {
    const ready = active && !busy && !externalBusy && Boolean(getSnapshot()?.available);
    const locked = Boolean(pending);
    for (const input of inputs) input.disabled = !ready || locked;
    for (const node of buttons) node.disabled = !ready || locked;
    cliSave.disabled = !ready || Boolean(pending && pending.kind !== "cli");
    lmSave.disabled = !ready || Boolean(pending && pending.kind !== "lmstudio");
    localSave.disabled = !ready || Boolean(pending && pending.kind !== "local") || (!pending && !localSetups.some(row => row.name === localSetup.value));
    localSave.textContent = pending?.kind === "local" ? "Check local setup save" : "Use local setup for chat";
    cliSave.textContent = pending?.kind === "cli" ? "Check model save" : "Use this model for chat";
    lmSave.textContent = pending?.kind === "lmstudio" ? "Check LM Studio save" : "Save LM Studio connection";
    cliPanel.hidden = selectedPath !== "cli"; lmPanel.hidden = selectedPath !== "lmstudio"; localPanel.hidden = selectedPath !== "local";
    note.hidden = selectedPath === "api";
    const running = authJob && ["starting", "waiting", "running"].includes(authJob.phase);
    authStart.disabled = !ready || locked || Boolean(running) || authNeedsRefresh || authProvider?.installed === false;
    authComplete.disabled = !ready || locked || authNeedsRefresh;
    authCancel.hidden = !running; authComplete.hidden = !running || !authJob.requires_code;
    authCode.parentNode.hidden = !running || !authJob.requires_code;
    authLink.hidden = !running || !authJob.sign_in_url;
    authScopeNote.textContent = transport.value === "claude_agent_sdk" ? "Claude's portable Primary and Review profiles share one login. A second sign-in is normally unnecessary." : "Codex and Grok use separate Primary and Review sign-in profiles.";
    refreshModels.textContent = refreshPending ? `Check ${CLI_ACCOUNT_NAMES[refreshTransport]} update request`
      : startupTransport ? `Updating ${CLI_ACCOUNT_NAMES[startupTransport]}…` : "Update account software and model list";
    refreshModels.disabled = !ready || Boolean(pending) || Boolean(refreshJob?.active) || Boolean(startupTransport);
    installAccount.hidden = authProvider?.installed !== false; installAccount.disabled = refreshModels.disabled;
    cancelRefresh.hidden = !refreshJob?.active; cancelRefresh.disabled = !ready;
    modelRefreshProgress.hidden = !refreshJob?.active && !startupTransport && !(busy && refreshPending);
    scheduleAuthRefresh();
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
      ? `${name} software check finished. ${cliModelRows(getSnapshot(), refreshTransport).length ? "Model choices are ready." : "The model list is still unavailable; use the account default or a custom model ID."}`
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
        const name = CLI_ACCOUNT_NAMES[startupTransport]; startupTransport = null;
        await refreshStatus();
        if (!active || controller.signal.aborted) return;
        modelRefreshNote.textContent = `${name}'s update finished. Review the model list, or request a new check if needed.`;
        controls(); return;
      }
      const job = data.jobs.jobs.find(row => row.job_id === refreshJob.job_id);
      if (!job) throw new Error("Missing account update record");
      refreshJob = job; await showModelRefresh();
    } catch { if (active) { modelRefreshNote.textContent = "Could not read account update progress. Its saved request remains in Settings > System > Runtime updates."; scheduleModelRefresh(); } }
    finally { controllers.delete(controller); }
  }
  async function startModelRefresh() {
    if (!active || busy || externalBusy || pending || refreshJob?.active || startupTransport) return;
    const current = ++epoch;
    let admitted = false;
    const controller = new AbortController(); controllers.add(controller); busy = true; controls();
    modelRefreshNote.textContent = "Requesting an account software and model-list check…";
    try {
      if (!refreshPending) {
        const data = await runtimeUpdates.read(controller.signal);
        if (!active || current !== epoch || controller.signal.aborted) return;
        refreshTransport = transport.value;
        if (startupActive(data, refreshTransport)) {
          startupTransport = refreshTransport; refreshUntil = Date.now() + 630000;
          modelRefreshNote.textContent = `${CLI_ACCOUNT_NAMES[startupTransport]} is already updating. No second update was started. You can keep using your current chat.`;
          scheduleModelRefresh(); return;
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
  function catalog() {
    const value = getSnapshot()?.cli_model_catalogs?.[transport.value];
    const models = cliModelRows(getSnapshot(), transport.value);
    const chosen = models.find(row => row.model === cliModel.value);
    const previous = reasoning.value;
    advertised.replaceChildren(); option(advertised, "configured-default", transport.value === "claude_agent_sdk" ? "Agent Rocko default (Sonnet)" : "Use account default");
    for (const row of models) option(advertised, row.model, row.display_name || row.model);
    option(advertised, "__custom", !chosen && cliModel.value !== "configured-default" ? `Custom model: ${cliModel.value}` : "Enter another model ID…");
    advertised.value = chosen?.model || (cliModel.value === "configured-default" ? "configured-default" : "__custom");
    const names = { minimal: "Minimal", low: "Low", medium: "Medium", high: "High", xhigh: "Extra high", max: "Maximum", ultra: "Ultra" };
    const reportedDefault = names[chosen?.default_reasoning_effort];
    reasoning.replaceChildren(); option(reasoning, "", transport.value === "claude_agent_sdk" ? "Default (Medium)" : reportedDefault ? `Default (${reportedDefault})` : "Default (provider decides)");
    const allowed = new Set(cliReasoningLevels(transport.value));
    const efforts = cliReasoningLevels(transport.value, chosen);
    const labels = { minimal: "Minimal", low: "Low (faster)", medium: "Medium (balanced)", high: "High (thorough)", xhigh: "Extra high", max: "Maximum", ultra: "Ultra" };
    for (const effort of efforts) option(reasoning, effort, labels[effort] || effort);
    if (previous && allowed.has(previous) && !efforts.includes(previous)) option(reasoning, previous, `${previous} (saved choice; support unverified)`);
    reasoning.value = allowed.has(previous) ? previous : "";
    reasoningHelp.textContent = chosen?.reasoning_supported === false ? "This model does not offer an adjustable reasoning level."
      : chosen?.reasoning_efforts.some(level => names[level]) ? "Higher levels can take longer. These choices come from the model's reported support."
      : `Levels accepted by ${CLI_ACCOUNT_NAMES[transport.value]}; this model has not reported which it supports. Choose Default if unsure.`;
    const name = CLI_ACCOUNT_NAMES[transport.value];
    metadata.textContent = `${name}${value?.cli_version ? ` ${value.cli_version}` : ""}: ${models.length
      ? `${models.length} model choices from the installed version${value.status === "stale" ? " (earlier list; refresh failed)" : ""}. Account access is checked when you chat.`
      : "The model list is unavailable. Use the default now, enter an ID in Advanced, or use the software and model-list update below."}`;
    if (!refreshJob && !refreshPending && !modelRefreshBox.contains?.(documentRef.activeElement)) {
      const target = !models.length || value?.status === "stale" ? quickModelRefresh : cliAdvanced;
      if (modelRefreshBox.parentNode !== target) target.append(modelRefreshBox);
    }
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
          const endpoint = validOrigin(), bridge = lmBridge.value.trim();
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
      note.textContent = kind === "local"
        ? "Local default saved. After active work finishes, restart Agent Rocko, then open Models > Load local > Saved load setups to review and load it. Saving did not start a model."
        : "Saved. Restart Rocko after active work finishes to apply this configuration. No account or model was contacted.";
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
      const hosts = { codex_cli: ["auth.openai.com", "chatgpt.com"], grok_cli: ["accounts.x.ai"], claude_agent_sdk: ["claude.ai", "claude.com", "platform.claude.com"] };
      if (url.protocol !== "https:" || url.username || url.password || (url.port && url.port !== "443") || !hosts[transport.value].includes(url.hostname) || value.sign_in_url.length > 8192) throw new Error("invalid official sign-in URL");
    }
    return value;
  }
  async function authAction(kind) {
    if (!active || busy || externalBusy || pending) return;
    let body;
    if (kind === "status") body = { action: "cli.auth.status" };
    else if (kind === "start") body = { action: "cli.auth.start", transport: transport.value, role: authProfile.value, confirmed: true };
    else {
      if (!authJob) return;
      body = { action: `cli.auth.${kind}`, job_id: authJob.job_id };
      if (kind === "complete") {
        if (!authCode.value.trim()) { authNote.textContent = "Paste the code from this attempt before submitting."; return; }
        body.code = authCode.value.trim(); authCode.value = "";
      }
    }
    const current = ++epoch; busy = true; controls();
    try {
      const result = await invoke("/models/fleet", { method: "POST", body, readOnly: kind === "status" });
      if (!active || current !== epoch) return;
      if (result?.schema_version !== 1) throw new Error("invalid sign-in result");
      if (kind === "status") {
        if (typeof result.available !== "boolean") throw new Error("invalid availability");
        if (!result.available) { authJob = null; authProvider = null; authNeedsRefresh = true; authNote.textContent = "Portable CLI sign-in is unavailable here. Review the CLI installation and portable profile in Settings."; return; }
        if (!Array.isArray(result.providers) || result.providers.length > 3) throw new Error("invalid providers");
        authProvider = result.providers.find(row => row.transport === transport.value);
        if (!authProvider || typeof authProvider.installed !== "boolean" || !Array.isArray(authProvider.jobs) || authProvider.jobs.length > 16) throw new Error("invalid provider status");
        const jobs = authProvider.jobs.filter(row => row.role === authProfile.value);
        authJob = jobs.length ? validateJob(jobs[jobs.length - 1]) : null;
      } else authJob = validateJob(result.job);
      authNeedsRefresh = false;
      if (authJob?.job_id !== authPollJob) { authPollJob = authJob?.job_id || null; authPollUntil = Date.now() + 600000; }
      if (authJob?.sign_in_url) authLink.href = authJob.sign_in_url; else authLink.removeAttribute?.("href");
      authNote.textContent = authProvider?.installed === false ? "The portable CLI is not installed. Use Install account software, then refresh sign-in."
        : authJob ? `${authJob.phase}: ${authJob.detail}${authJob.device_code ? ` Device code: ${authJob.device_code}.` : ""}${authJob.phase === "completed" ? " Sign-in command completed; a normal chat checks model access." : " Refresh sign-in after completing the browser step."}`
          : "CLI installation found. Existing authentication was not probed. Sign in if needed, or save and verify with a normal chat.";
    } catch {
      if (active && current === epoch) { authNeedsRefresh = true; authNote.textContent = "Sign-in status could not be confirmed. Refresh sign-in before starting another attempt. Authorization codes are never retried automatically."; }
    } finally {
      if (Object.hasOwn(body, "code")) body.code = "";
      authCode.value = "";
      if (current === epoch) { busy = false; controls(); }
    }
  }
  function scheduleAuthRefresh() {
    if (authTimer !== null) { clearTimeout(authTimer); authTimer = null; }
    if (!active || busy || externalBusy || pending || selectedPath !== "cli" || !authJob || !["starting", "waiting", "running"].includes(authJob.phase) || Date.now() >= authPollUntil) return;
    authTimer = setTimeout(() => { authTimer = null; if (Date.now() < authPollUntil) authAction("status"); }, 5000);
    authTimer.unref?.();
  }
  function clearAuthSelection() {
    authProvider = null; authJob = null; authNeedsRefresh = false; authCode.value = ""; authLink.removeAttribute?.("href");
    authNote.textContent = "Sign in only if this account is not connected yet. Your existing login is kept; the first chat reply checks model access.";
    controls();
  }
  transport.addEventListener("change", () => { cliModel.value = "configured-default"; reasoning.value = ""; clearAuthSelection(); catalog(); });
  authProfile.addEventListener("change", clearAuthSelection);
  cliModel.addEventListener("input", catalog);
  advertised.addEventListener("change", () => {
    if (advertised.value === "__custom") { cliAdvanced.open = true; cliModel.focus?.(); return; }
    if (advertised.value) {
      cliModel.value = advertised.value;
      const chosen = cliModelRows(getSnapshot(), transport.value).find(row => row.model === cliModel.value);
      if (chosen?.reasoning_supported === false) reasoning.value = "";
      catalog();
    }
  });
  return {
    setExternalBusy(value) { if (externalBusy !== Boolean(value)) { externalBusy = Boolean(value); controls(); } },
    setPath(path) { selectedPath = path; if (path !== "cli") authCode.value = ""; controls(); },
    setSnapshot() {
      const settings = getSnapshot()?.harness?.saved?.settings;
      if (settings && !draftLoaded) {
        draftLoaded = true;
        if (settings.cli.worker) { transport.value = settings.cli.worker.transport; cliModel.value = settings.cli.worker.model; tokens.value = String(settings.cli.worker.context_tokens); reasoning.value = settings.cli.worker.reasoning_effort; }
        if (settings.lm_studio) { lmOrigin.value = settings.lm_studio.endpoint; lmBridge.value = settings.lm_studio.windows_python; }
      }
      catalog(); controls();
      if (advertised.value === "__custom") cliAdvanced.open = true;
    },
    suspend() { active = false; epoch += 1; busy = false; authCode.value = ""; if (refreshTimer !== null) clearTimeout(refreshTimer); for (const controller of controllers) controller.abort(); controls(); },
    resume() { active = true; controls(); scheduleModelRefresh(); },
    dispose() { active = false; epoch += 1; authCode.value = ""; if (authTimer !== null) clearTimeout(authTimer); if (refreshTimer !== null) clearTimeout(refreshTimer); for (const controller of controllers) controller.abort(); },
  };
}
