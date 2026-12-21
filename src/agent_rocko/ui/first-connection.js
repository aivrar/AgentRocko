"use strict";

import { createSetupOptions, CLI_ACCOUNT_NAMES, primarySaveMessage, waitingForPrimary } from "./setup-options.js";
import { pastedApiKey } from "./endpoint-settings.js";

const REMOTE_API_PRESETS = { openrouter: "https://openrouter.ai/api/v1", deepseek: "https://api.deepseek.com/v1" };
const ROUTE_FIELDS = ["route_ref", "provider_id", "endpoint", "model", "privacy", "context_tokens", "capacity", "credential_ref", "timeout_seconds", "transport", "usage_policy", "max_output_tokens"];
const NO_EFFECT = new Set(["models.endpoints.invalid_request", "models.endpoints.conflict", "models.endpoints.cancelled", "models.endpoints.unavailable", "models.endpoints.local_ui_required"]);
const canonicalEndpoint = value => {
  const base = value.trim().replace(/\/+$/, "").replace(/\/(?:chat\/completions|models)$/, "");
  try {
    const url = new URL(base);
    return ["http:", "https:"].includes(url.protocol) && !url.username && !url.password && !url.search && !url.hash
      ? `${url.origin}${url.pathname.replace(/\/+$/, "")}` : base;
  } catch { return base; }
};
const record = value => value !== null && typeof value === "object" && !Array.isArray(value);
const validOutputLimit = n => Number.isSafeInteger(n) && n > 0 && n <= 2147483647;
const limitFor = (limits, provider) => Object.hasOwn(limits, provider) ? limits[provider] : 0;
const same = (left, right) => {
  if (left === right) return true;
  if (Array.isArray(left) || Array.isArray(right)) return Array.isArray(left) && Array.isArray(right) && left.length === right.length && left.every((item, index) => same(item, right[index]));
  if (!record(left) || !record(right)) return false;
  const keys = Object.keys(left);
  return keys.length === Object.keys(right).length && keys.every(key => Object.hasOwn(right, key) && same(left[key], right[key]));
};

export function createFirstConnectionRenderer({ panel, applicationClient, makeIdentity, documentRef = globalThis.document, navigate = () => {}, prepareChat = () => false, initialPath = null, onStatus = () => {} }) {
  return function renderFirstConnection() {
    let active = true, disposed = false, busy = false, epoch = 0, snapshot = null, plan = null;
    let needsRefresh = false, initialSelectionApplied = false, preferredRoute = null, preferredKey = null;
    let optionBusy = false, optionLocked = false, setupOptions = null, standaloneKey = null, discovered = [], lastCheck = null;
    let contextEdited = false, contextNeedsInput = false;
    const linuxHost = () => applicationClient.hostPlatform?.() === "linux";
    let primaryPoll;
    function pollPrimary() {
      if (!active) return;
      if (busy || optionBusy) primaryPoll = setTimeout(pollPrimary, 1000);
      else readStatus();
    }
    const controllers = new Set();
    const inputs = [];
    const el = (tag, className = "", text = "") => {
      const node = documentRef.createElement(tag); node.className = className; node.textContent = text; return node;
    };
    const root = el("section", "models-runtime-stack first-connection");
    const card = el("section", "panel models-runtime-stack");
    const feedback = el("p", "inline-notice", "Reading saved connections...");
    feedback.setAttribute("role", "status"); feedback.setAttribute("aria-live", "polite");
    const summary = el("p", "creator-help");
    const form = el("div", "models-runtime-stack");
    const choices = el("div", "models-runtime-stack");
    const optionsPanel = el("div", "models-runtime-stack");
    function option(select, value, text) { const node = el("option", "", text); node.value = value; select.append(node); }
    function field(parent, label, type, hint, value = "") {
      const wrapper = el("label", "creator-field");
      const input = el(type === "select" ? "select" : "input", "creator-input");
      if (type !== "select") input.type = type;
      input.value = value; input.setAttribute("aria-label", label); inputs.push(input);
      wrapper.append(el("span", "creator-field-label", label), input, el("small", "creator-field-help", hint));
      parent.append(wrapper); return input;
    }
    function button(text, action) { const node = el("button", "button secondary", text); node.type = "button"; node.addEventListener("click", action); return node; }
    const path = field(choices, "Connection path", "select", "Start with one connection. Rocko can help you expand after chat works.");
    for (const [value, label] of [["api", "API (hosted or local server)"], ["cli", "AI account (Codex, Grok, Claude, Antigravity)"], ["lmstudio", "LM Studio"], ["local", "Local models / GPU"]]) option(path, value, label);
    path.value = ["api", "cli", "lmstudio", "local"].includes(initialPath) ? initialPath : "api";
    const saved = field(form, "Connection to use", "select", "Choose a saved connection or add one below.");
    option(saved, "new", "Add a connection"); saved.value = "new";
    const newForm = el("div", "creator-form-grid two");
    const kind = field(newForm, "Connection type", "select", "Known providers fill their official API addresses. Other OpenAI-compatible API accepts a custom address.");
    for (const [value, label] of [["openrouter", "OpenRouter"], ["deepseek", "DeepSeek"], ["local", "Local server / LM Studio"], ["compatible", "Other OpenAI-compatible API"]]) option(kind, value, label);
    kind.value = "openrouter";
    const provider = field(newForm, "Provider name", "text", "A short lowercase name to group this provider's request budget.", "openrouter"); provider.maxLength = 64;
    const endpoint = field(newForm, "API base URL", "url", "Include the API path, such as /v1. Local addresses must be reachable from Rocko's runtime.", "https://openrouter.ai/api/v1"); endpoint.maxLength = 2048;
    const bridge = field(newForm, "API Windows Python path", "text", "Optional WSL bridge to Windows loopback: /mnt/c/.../python.exe. Leave blank for a directly reachable server. You manage the loaded model and context in LM Studio."); bridge.maxLength = 4096;
    const account = field(newForm, "Cloudflare account ID", "text", "Required only for Cloudflare Workers AI.");
    account.maxLength = 32; account.parentNode.hidden = true;
    const usage = field(newForm, "Account usage", "select", "Your declaration, not a verified balance. Free/trial routes can use explicitly configured free backups on rate limits.");
    for (const [value, label] of [["unknown","Unknown"],["free_tier","Free tier"],["trial","Limited trial"],["metered","Metered / paid"]]) option(usage, value, label);
    const model = field(newForm, "Model ID", "text", "Enter the model ID, or use Find available models to choose one. Local servers need the ID of a loaded model."); model.maxLength = 512;
    const context = field(newForm, "Context size", "number", "Hosted APIs use the advertised limit when available. Enter a smaller value to keep your own cap. Local servers require their actual loaded context; 16384 is an unverified starting value.", "16384");
    context.min = "512"; context.max = "2097152"; context.step = "1";
    context.addEventListener("input", () => { contextEdited = true; contextNeedsInput = false; updateControls(); });
    function advertisedContext(value, current) {
      if (!Number.isSafeInteger(value) || value < 512) return current;
      return Math.min(2097152, value, contextEdited ? current : Infinity);
    }
    const keyChoice = field(newForm, "API key choice", "select", "Use a matching saved key, enter a new key, or select no key for a server that does not require one.");
    const secret = field(newForm, "New API key", "password", "Saved in Rocko's encrypted vault. Never included in chat or browser storage.");
    secret.autocomplete = "off"; secret.spellcheck = false; secret.maxLength = 16384;
    const discoveryActions = el("div", "creator-actions");
    const saveKey = button("Save API key", () => saveDiscoveryKey());
    const discover = button("Find available models", () => discoverModels());
    const check = button("Check connection", () => checkConnection());
    discoveryActions.append(saveKey, discover, check);
    const modelChoices = field(newForm, "Advertised model", "select", "Choose an advertised ID. Account access and the usable context still need verification.");
    modelChoices.parentNode.hidden = true;
    const providerNote = el("p", "creator-help");
    const usageLink = el("a", "creator-help", "Account usage and limits");
    usageLink.target = "_blank"; usageLink.rel = "noopener noreferrer"; usageLink.hidden = true;
    const discoveryNote = el("p", "creator-help", "Find available models contacts only this endpoint. Save a new key first, or choose No API key to request a public catalog.");
    form.append(newForm, providerNote, usageLink, discoveryActions, discoveryNote,
      el("p", "creator-help", "Saving does not contact the provider. To test a hosted connection separately, choose Check connection. A check can send up to three small requests and may use provider credit."));
    const selectedDetails = el("p", "creator-help");
    const budgetDetails = el("p", "creator-help");
    const save = button("Save and use for chat", () => saveConnection()); save.className = "button primary";
    const refresh = button("Refresh saved status", () => readStatus());
    const chat = button("Open current Chat", () => navigate("chat", "conversation"));
    chat.className = "button secondary first-connection-chat";
    const advanced = button("Advanced connections and role settings", () => navigate("models", "connections"));
    const actions = el("div", "creator-actions"); actions.append(save, refresh);
    const heading = el("h2", "", "Connect a model");
    card.append(heading,
      el("p", "", "Choose an AI for Chat. Once it works, Rocko can help you set up the rest of your workspace."),
      summary, chat, choices, form, optionsPanel, selectedDetails, budgetDetails,
      el("p", "creator-help", "The selected chat model applies as soon as current work finishes."),
      actions, feedback,
      el("p", "creator-help", 'After your connection works, you can ask: "Check my available connections and hardware, then help me set up models and roles."'), advanced);
    root.append(card); panel().replaceChildren(root);
    setupOptions = createSetupOptions({ container: optionsPanel, documentRef, applicationClient, makeIdentity,
      getSnapshot: () => snapshot, refreshStatus: () => readStatus(), same, navigate, prepareChat,
      onBusy(value, locked) { optionBusy = value; optionLocked = locked; updateControls(); },
      useLocalEndpoint(origin, windowsPython = "") { contextEdited = false; bridge.value = windowsPython; path.value = "api"; saved.value = "new"; kind.value = "local"; provider.value = "local"; endpoint.value = `${origin}/v1`; secret.value = ""; clearDiscovery(); populateKeys("none"); setupOptions.setPath("api"); updateControls(); },
    });
    setupOptions.setPath(path.value);
    path.addEventListener("change", () => { initialSelectionApplied = true; secret.value = ""; setupOptions.setPath(path.value); updateControls(); });

    function smallWindow(tokens, minimum) {
      return Number.isSafeInteger(tokens) && Number.isSafeInteger(minimum) && tokens < minimum
        ? `This model has ${tokens.toLocaleString()} tokens, chat needs about ${minimum.toLocaleString()}.` : "";
    }
    function updateControls() {
      const editable = active && !busy && !optionBusy && !optionLocked && snapshot?.available && !plan && !standaloneKey && !needsRefresh;
      for (const input of inputs) input.disabled = !editable;
      form.hidden = path.value !== "api";
      chat.hidden = !(snapshot?.primary_chat_ready ?? (snapshot?.harness?.primary?.loaded_transport || snapshot?.harness?.primary?.loaded_route_ref));
      selectedDetails.hidden = path.value !== "api"; budgetDetails.hidden = path.value !== "api"; save.hidden = path.value !== "api";
      newForm.hidden = saved.value !== "new";
      discoveryActions.hidden = saved.value !== "new"; discoveryNote.hidden = saved.value !== "new";
      const emptyKey = !pastedApiKey(secret.value);
      saveKey.hidden = keyChoice.value !== "new"; saveKey.disabled = !editable || saved.value !== "new" || emptyKey;
      discover.disabled = !editable || saved.value !== "new" || keyChoice.value === "new";
      check.disabled = discover.disabled || kind.value === "local";
      modelChoices.parentNode.hidden = discovered.length === 0;
      provider.disabled = !editable || kind.value !== "compatible";
      provider.parentNode.hidden = kind.value !== "compatible";
      endpoint.disabled = !editable || Object.hasOwn(REMOTE_API_PRESETS, kind.value);
      endpoint.parentNode.hidden = Object.hasOwn(REMOTE_API_PRESETS, kind.value);
      bridge.parentNode.hidden = kind.value !== "local" || linuxHost();
      account.parentNode.hidden = kind.value !== "cloudflare";
      const directoryEntry = snapshot?.hosted_providers?.find(row => row.provider_id === kind.value);
      providerNote.textContent = directoryEntry ? directoryEntry.note + " Remaining balance is unknown unless the provider exposes it." : "";
      providerNote.hidden = saved.value !== "new" || !directoryEntry;
      usageLink.hidden = saved.value !== "new" || !directoryEntry;
      if (directoryEntry?.usage_url?.startsWith("https://")) usageLink.setAttribute("href", directoryEntry.usage_url);
      secret.disabled = !active || busy || optionBusy || optionLocked || Boolean(standaloneKey) || !snapshot?.available || needsRefresh || (Boolean(plan) && plan.steps[plan.index]?.kind !== "key") || keyChoice.value !== "new";
      secret.parentNode.hidden = saved.value !== "new" || keyChoice.value !== "new";
      if (plan?.steps[plan.index]?.state === "uncertain-key") secret.disabled = true;
      const route = snapshot?.saved?.routes?.find(row => row.route_ref === saved.value);
      const providerId = route?.provider_id || provider.value;
      const settings = snapshot?.harness?.saved?.settings;
      const needed = Math.max(2, (settings?.background_slots ?? 1) + 1);
      const narrow = route ? snapshot.chat_windows?.[route.route_ref]?.chat_window_message
        : smallWindow(Number(context.value), lastCheck?.result.minimum_chat_tokens ??
            (kind.value === "local" ? snapshot?.draft_minimum_chat_tokens : null));
      const unchangedPrimary = !plan && route && settings?.primary_route_ref === route.route_ref && !settings.cli.worker && limitFor(snapshot.provider_limits, providerId) >= needed;
      const keyRequired = plan ? plan.steps[plan.index]?.kind === "key" : saved.value === "new" && keyChoice.value === "new";
      save.disabled = !active || busy || optionBusy || optionLocked || Boolean(standaloneKey) || !snapshot?.available || needsRefresh || unchangedPrimary || Boolean(route && narrow) || (keyRequired && emptyKey) || plan?.steps[plan.index]?.state === "uncertain-key";
      save.textContent = plan?.steps[plan.index]?.state === "unconfirmed" ? "Check save" : plan ? "Continue setup" : narrow ? "Save connection only" : "Save and use for chat";
      refresh.disabled = !active || busy || optionBusy; chat.disabled = !active || busy || optionBusy; advanced.disabled = !active || busy || optionBusy;
      root.setAttribute("aria-busy", String(busy || optionBusy));
      selectedDetails.textContent = route ? `${route.model} at ${route.endpoint}. ${unchangedPrimary ? "This is already your saved primary." : "The saved route and key will be reused."}` : "";
      if (narrow) selectedDetails.textContent = narrow + " This connection can be used for a narrower role.";
      budgetDetails.textContent = snapshot?.available && limitFor(snapshot.provider_limits, providerId) < needed
        ? `Saving will set the ${providerId} request budget to at least ${needed}: one for chat plus the configured background workers. Other provider budgets remain unchanged.`
        : "The existing provider request budget will be preserved. Chat and background work share this budget. Each new API connection allows one Rocko request at a time; this does not measure the server capacity.";
      setupOptions?.setExternalBusy(busy || Boolean(plan) || Boolean(standaloneKey) || needsRefresh);
    }
    function populateKeys(preferred = keyChoice.value) {
      keyChoice.replaceChildren(); option(keyChoice, "none", "No API key"); option(keyChoice, "new", "Enter a new API key");
      const matches = (snapshot?.credentials || []).filter(row => row.provider === provider.value && row.base_url === canonicalEndpoint(endpoint.value));
      for (const row of matches) option(keyChoice, row.credential_ref, row.credential_ref);
      keyChoice.value = ["none", "new"].includes(preferred) || matches.some(row => row.credential_ref === preferred) ? preferred
        : matches[0]?.credential_ref || (Object.hasOwn(REMOTE_API_PRESETS, kind.value) ? "new" : "none");
      updateControls();
    }
    kind.addEventListener("change", () => {
      contextEdited = false;
      provider.value = Object.hasOwn(REMOTE_API_PRESETS, kind.value) ? kind.value : kind.value === "local" ? "local" : "compatible";
      endpoint.value = kind.value === "cloudflare" && account.value.trim()
        ? (REMOTE_API_PRESETS.cloudflare || "").replace("{account_id}", account.value.trim())
        : Object.hasOwn(REMOTE_API_PRESETS, kind.value) ? REMOTE_API_PRESETS[kind.value]
        : kind.value === "local" ? "http://127.0.0.1:1234/v1" : "";
      bridge.value = ""; secret.value = ""; clearDiscovery(); populateKeys("");
    });
    account.addEventListener("input", () => {
      contextEdited = false;
      endpoint.value = (REMOTE_API_PRESETS.cloudflare || "").replace("{account_id}", account.value.trim() || "{account_id}");
      clearDiscovery(); populateKeys("");
    });
    provider.addEventListener("input", () => { contextEdited = false; secret.value = ""; clearDiscovery(); populateKeys(""); });
    endpoint.addEventListener("input", () => { contextEdited = false; secret.value = ""; clearDiscovery(); populateKeys(""); });
    bridge.addEventListener("input", () => { clearDiscovery(); updateControls(); });
    keyChoice.addEventListener("change", () => { secret.value = ""; clearDiscovery(); updateControls(); });
    secret.addEventListener("input", updateControls);
    model.addEventListener("input", () => { lastCheck = null; updateControls(); });
    modelChoices.addEventListener("change", () => {
      lastCheck = null;
      const selected = discovered.find(row => row.id === modelChoices.value);
      if (!selected) return;
      model.value = selected.id;
      if (kind.value !== "local" && Number.isSafeInteger(selected.context_tokens) && selected.context_tokens >= 512) {
        context.value = String(advertisedContext(selected.context_tokens, Number(context.value)));
      }
      updateControls();
      discoveryNote.textContent = selected.context_tokens === null ? "This endpoint did not advertise a context limit. Enter the usable context explicitly." : `Advertised maximum: ${selected.context_tokens} tokens. Context size uses this advertised ceiling for hosted APIs; adjust it for your account. Local servers still need their actual loaded context.`;
    });
    saved.addEventListener("change", () => { secret.value = ""; updateControls(); });

    async function request(body, effect) {
      const controller = new AbortController(); controllers.add(controller);
      try { return await applicationClient.invoke("/models/fleet", { method: "POST", body, readOnly: !effect, timeoutMs: body.action === "endpoints.check" ? 55000 : 15000, signal: controller.signal }); }
      finally { controllers.delete(controller); }
    }
    function applyStatus(value) {
      if (!value || value.schema_version !== 1 || typeof value.available !== "boolean") throw new Error("invalid status");
      if (value.available && (!Array.isArray(value.saved?.routes) || value.saved.routes.length > 32 || !Number.isSafeInteger(value.saved.revision) || value.saved.revision < 0 ||
          value.saved.routes.some(row => !record(row) || typeof row.route_ref !== "string" || !row.route_ref.startsWith("endpoint:") || typeof row.provider_id !== "string" || typeof row.endpoint !== "string" || typeof row.model !== "string") ||
          !Array.isArray(value.credentials) || value.credentials.length > 128 || !Number.isSafeInteger(value.harness?.saved?.revision) ||
          value.credentials.some(row => !record(row) || typeof row.credential_ref !== "string" || typeof row.provider !== "string" || typeof row.base_url !== "string" || typeof row.version !== "string") ||
          !record(value.harness.saved.settings) || !record(value.harness.saved.settings.cli) || !record(value.harness.saved.settings.provider_limits) || !record(value.provider_limits))) throw new Error("invalid status");
      snapshot = value;
      for (const row of value.hosted_providers || []) {
        if (!row.available) continue;
        if (!/^[a-z0-9._-]+$/.test(row.provider_id) || !row.endpoint.startsWith("https://")) continue;
        REMOTE_API_PRESETS[row.provider_id] = row.endpoint;
        if (![...kind.children].some(item => item.value === row.provider_id)) option(kind, row.provider_id, row.name);
      }
      if (!value.available) { heading.textContent = "Model connections"; summary.textContent = "Connection settings are unavailable in this session."; return; }
      if (!initialSelectionApplied && initialPath === null) {
        if (value.harness.primary?.configured_local_route_ref) path.value = "local";
        else if (value.harness.primary?.configured_cli_transport || value.harness.primary?.loaded_transport) path.value = "cli";
        setupOptions.setPath(path.value);
      }
      const chosen = preferredRoute || (!initialSelectionApplied && value.harness.primary?.configured_route_ref) || saved.value;
      preferredRoute = null; initialSelectionApplied = true;
      saved.replaceChildren(); option(saved, "new", "Add a connection");
      for (const route of value.saved.routes) option(saved, route.route_ref, `${route.model} (${route.route_ref})`);
      saved.value = value.saved.routes.some(row => row.route_ref === chosen) ? chosen : "new";
      const primary = value.harness.primary;
      heading.textContent = primary?.configured_route_ref || primary?.configured_local_route_ref || primary?.configured_cli_transport
        ? "Manage model connections" : value.saved.routes.length ? "Choose a chat model" : "Connect your first model";
      summary.textContent = primary?.configured_route_ref ? `Saved primary: ${primary.configured_route_ref}.`
        : primary?.configured_local_route_ref ? `Saved local primary: ${primary.configured_local_route_ref}. Load its exact setup through Models > Load if needed.`
        : primary?.configured_cli_transport ? `Your chat account: ${CLI_ACCOUNT_NAMES[primary.configured_cli_transport] || "Saved account"}.` : "No saved primary model is selected.";
      if (primary?.apply_mode === "when_idle") summary.textContent += " " + waitingForPrimary;
      else if (primary?.installation_message) summary.textContent += " " + primary.installation_message;
      else if (primary?.apply_reason) summary.textContent += " " + primary.apply_reason;
      else if (!primary?.apply_mode && (value.restart_required || value.harness.restart_required)) summary.textContent += " Restart required to apply saved changes.";
      if (value.source === "startup_override" || value.harness.overridden?.length) summary.textContent += " Explicit launch settings override saved choices; review them in Advanced settings.";
      if (!value.primary_chat_ready && (value.load_error || value.harness.error)) summary.textContent += " Startup configuration needs attention; review Advanced settings.";
      if (!primary?.installation_message && (primary?.loaded_route_ref || primary?.loaded_transport)) summary.textContent += " Send a message in Chat to check the connection.";
      populateKeys(preferredKey || keyChoice.value); preferredKey = null;
      onStatus(value);
      clearTimeout(primaryPoll);
      if (primary?.apply_mode === "when_idle") primaryPoll = setTimeout(pollPrimary, 1000);
    }
    async function readStatus(completionMessage = null) {
      if (!active || busy || optionBusy) return;
      const current = ++epoch; busy = true; updateControls();
      try {
        if (applicationClient.readHostPlatform) {
          await applicationClient.readHostPlatform();
          if (!active || current !== epoch) return;
        }
        const value = await request({ action: "endpoints.status" }, false);
        if (!active || current !== epoch) return;
        applyStatus(value);
        setupOptions.setSnapshot();
        needsRefresh = !value.available;
        const step = plan?.steps[plan.index];
        if (standaloneKey && value.available) {
          const found = value.credentials.find(row => row.credential_ref === standaloneKey.ref && row.provider === standaloneKey.provider && row.base_url === standaloneKey.base_url);
          if (found) { keyChoice.value = found.credential_ref; feedback.textContent = "The key is present in the vault. Find available models or finish the connection."; }
          else feedback.textContent = "The key is not present. Enter it again if you want to save it; it was not retried automatically.";
          standaloneKey = null;
        } else if (step?.state === "uncertain-key" && value.available) {
          const found = value.credentials.find(row => row.credential_ref === step.ref && row.provider === step.provider && row.base_url === step.base_url && typeof row.version === "string");
          if (found) { plan.index += 1; feedback.textContent = "The key is present in the vault. Continue setup to save the connection and primary choice."; }
          else { step.state = "ready"; feedback.textContent = "The key is not present in the vault. Enter it again before continuing; it was not retried automatically."; }
        } else feedback.textContent = !value.available ? "Connection settings are unavailable. No changes were made by this status read."
          : completionMessage || (plan ? "Partial setup is retained. Continue with the same pending save request." : "Saved status loaded. No model was contacted.");
      } catch { if (active && current === epoch) { needsRefresh = true; feedback.textContent = "Could not read saved status. Refresh before continuing; no connection health result is available."; } }
      finally { if (current === epoch) { busy = false; updateControls(); } }
    }
    function clearDiscovery() {
      lastCheck = null;
      contextNeedsInput = false;
      discovered = []; modelChoices.replaceChildren();
      discoveryNote.textContent = "Find available models contacts only this endpoint. Save a new key first, or choose No API key to request a public catalog.";
    }
    function endpointTransport() {
      const executable = bridge.value.trim();
      if (linuxHost() || kind.value !== "local" || !executable) return {};
      const url = new URL(canonicalEndpoint(endpoint.value));
      if (url.protocol !== "http:" || !["127.0.0.1", "localhost"].includes(url.hostname)) throw new Error("The Windows bridge requires an HTTP Windows loopback URL.");
      if (!executable.startsWith("/") || !executable.toLowerCase().endsWith(".exe") || executable.length > 4096 || /[\u0000-\u001f\u007f]/.test(executable)) throw new Error("Enter an absolute WSL path to Windows Python, ending in .exe.");
      return { transport: { kind: "windows_loopback", windows_python: executable } };
    }
    function discoveryTarget() {
      const base = canonicalEndpoint(endpoint.value); let url;
      try { url = new URL(base); } catch { throw new Error("Enter a valid API base URL."); }
      if (/[{}]|%7[bd]/i.test(endpoint.value) || /[{}]|%7[bd]/i.test(base)) throw new Error(kind.value === "cloudflare" ? "Enter your Cloudflare account ID before continuing." : "Replace placeholder values in the API base URL before continuing.");
      if (base.length > 2048 || /\s/.test(base) || !["http:", "https:"].includes(url.protocol) || url.username || url.password || url.search || url.hash) throw new Error("Use an API URL without credentials, query or fragment.");
      if (!/^[a-z0-9][a-z0-9._-]{0,63}$/.test(provider.value)) throw new Error("Enter a short lowercase provider name.");
      return { provider_id: provider.value, endpoint: base, privacy: kind.value === "local" ? "local_only" : "remote_allowed", ...endpointTransport() };
    }
    async function saveDiscoveryKey() {
      if (!active || busy || optionBusy || saveKey.disabled) return;
      const key = pastedApiKey(secret.value);
      let target, nickname;
      try {
        target = discoveryTarget();
        if (!target.endpoint.startsWith("https://")) throw new Error("A saved API key requires HTTPS.");
        if (!key || key.includes("\0") || new TextEncoder().encode(key).length > 16384) throw new Error("Enter an API key of at most 16 KiB without null characters.");
        if (snapshot.credentials.length >= 128) throw new Error("The saved key limit is reached.");
        nickname = uniqueName("connect-key");
        if (snapshot.credentials.some(row => row.credential_ref === `${target.provider_id}:${nickname}`)) throw new Error("A setup key name already exists. Refresh before trying again.");
      } catch (error) { feedback.textContent = error.message; return; }
      standaloneKey = { ref: `${target.provider_id}:${nickname}`, provider: target.provider_id, base_url: target.endpoint };
      const body = { action: "endpoints.credential_save", provider: target.provider_id, nickname, base_url: target.endpoint, secret: key, expected_version: null };
      secret.value = ""; const current = ++epoch; busy = true; updateControls();
      let confirmed = false;
      try {
        const value = await request(body, true);
        if (!active || current !== epoch) return;
        if (value?.schema_version !== 1 || value.secret_included !== false || value.credential?.credential_ref !== standaloneKey.ref || value.credential.provider !== target.provider_id || value.credential.base_url !== target.endpoint || typeof value.credential.version !== "string") throw new Error("invalid key receipt");
        preferredKey = standaloneKey.ref; standaloneKey = null; confirmed = true;
        feedback.textContent = "API key saved. Find available models, then choose one and its usable context.";
      } catch { if (active && current === epoch) feedback.textContent = "Key save could not be confirmed. Refresh saved status; the cleared key will not be resubmitted automatically."; }
      finally { body.secret = ""; if (current === epoch) { busy = false; updateControls(); if (confirmed) await readStatus("API key saved. No model was contacted."); } }
    }
    async function discoverModels() {
      if (!active || busy || optionBusy || discover.disabled) return;
      let body;
      try {
        body = { action: "endpoints.models", ...discoveryTarget(), credential_ref: keyChoice.value === "none" ? null : keyChoice.value };
        if (body.credential_ref && !snapshot.credentials.some(row => row.credential_ref === body.credential_ref && row.provider === body.provider_id && row.base_url === body.endpoint)) throw new Error("Select a matching saved key or No API key.");
      } catch (error) { feedback.textContent = error.message; return; }
      const current = ++epoch; busy = true; clearDiscovery(); updateControls();
      feedback.textContent = "Reading this endpoint's advertised models...";
      try {
        const result = await request(body, true);
        if (!active || current !== epoch) return;
        if (result?.schema_version !== 1 || result.provider_id !== body.provider_id || result.endpoint !== body.endpoint || result.verification !== "advertised_only" || result.source !== "endpoint_models" || !Array.isArray(result.models) || result.models.length > 128 || !Number.isSafeInteger(result.count) || result.count < result.models.length || result.count > 4096 || result.returned_count !== result.models.length || result.truncated !== (result.count > result.models.length) || result.models.some(row => !record(row) || typeof row.id !== "string" || !row.id || new TextEncoder().encode(row.id).length > 512 || /[\u0000-\u001f\u007f]/.test(row.id) || !(row.context_tokens === null || (Number.isSafeInteger(row.context_tokens) && row.context_tokens > 0 && row.context_tokens <= 2147483647)) || (row.max_output_tokens != null && !validOutputLimit(row.max_output_tokens))) || new Set(result.models.map(row => row.id)).size !== result.models.length) throw new Error("invalid catalog");
        discovered = result.models; option(modelChoices, "", "Choose an advertised model");
        for (const row of discovered) option(modelChoices, row.id, row.id);
        modelChoices.value = "";
        feedback.textContent = `${result.returned_count} of ${result.count} advertised models listed.${result.truncated ? " The list is bounded; other model IDs can still be entered manually." : ""} No inference or account entitlement check was performed.`;
      } catch { if (active && current === epoch) feedback.textContent = "Could not read an advertised model list. Check this endpoint and its saved key, or enter the model ID manually. No model was loaded."; }
      finally { if (current === epoch) { busy = false; updateControls(); } }
    }
    async function checkHostedConnection(route, current) {
      let seconds = 0;
      const progress = () => {
        if (active && current === epoch) feedback.textContent = `Checking a real model reply... ${seconds}s elapsed; at most 45s and three small requests.`;
      };
      progress(); const timer = setInterval(() => { seconds += 1; progress(); }, 1000);
      try {
        const signature = () => JSON.stringify([route.provider_id, route.endpoint, route.credential_ref, route.model,
          snapshot.credentials.find(row => row.credential_ref === route.credential_ref)?.version ?? null]);
        const age = lastCheck ? Date.now() - lastCheck.observed : -1;
        const result = lastCheck && age >= 0 && age < 60000 && lastCheck.signature === signature()
          ? structuredClone(lastCheck.result) : await request({ action: "endpoints.check", provider_id: route.provider_id,
          endpoint: route.endpoint, credential_ref: route.credential_ref, privacy: "remote_allowed",
          model_ids: route.model ? [route.model] : [] }, true);
        if (!active || current !== epoch) return null;
        if (result?.schema_version !== 1 || result.provider_id !== route.provider_id || result.endpoint !== route.endpoint ||
            result.credential_ref !== route.credential_ref || typeof result.verified !== "boolean" ||
            !Array.isArray(result.attempts) || result.attempts.length > 3 || typeof result.next_step !== "string" ||
            (result.verified && (result.verification !== "small_inference" || typeof result.model !== "string" || !result.model ||
              result.model.length > 512 || /[\u0000-\u001f\u007f]/.test(result.model)))) throw new Error("Invalid connection-check result");
        if (result.verified) {
          route.model = result.model;
          const output = result.advertised_max_output_tokens ?? discovered.find(row => row.id === route.model)?.max_output_tokens;
          if (output != null && !validOutputLimit(output)) throw new Error("Invalid advertised output limit");
          if (output != null) route.max_output_tokens = output;
          else delete route.max_output_tokens;
          contextNeedsInput = !contextEdited && !(Number.isSafeInteger(result.advertised_context_tokens) && result.advertised_context_tokens >= 512);
          if (contextNeedsInput) discoveryNote.textContent = "This endpoint did not advertise a context limit. Enter the usable context explicitly before saving; the starting value is not a detected capacity.";
          route.context_tokens = advertisedContext(result.advertised_context_tokens, route.context_tokens);
          model.value = route.model; context.value = String(route.context_tokens);
          lastCheck = { signature: signature(), observed: Date.now(), result: structuredClone(result) };
        }
        return result;
      } finally { clearInterval(timer); }
    }
    async function checkConnection() {
      if (!active || busy || check.disabled) return;
      let route;
      try { route = { ...discoveryTarget(), credential_ref: keyChoice.value === "none" ? null : keyChoice.value,
        model: model.value.trim(), context_tokens: Number(context.value) };
        if (!Number.isSafeInteger(route.context_tokens) || route.context_tokens < 512) throw new Error("Enter a usable context size.");
      } catch (error) { feedback.textContent = error.message; return; }
      const current = ++epoch; busy = true; updateControls();
      try {
        const result = await checkHostedConnection(route, current);
        if (result) feedback.textContent = result.verified
          ? `Connection verified with ${result.model}. ${smallWindow(route.context_tokens, result.minimum_chat_tokens)} ${contextNeedsInput ? "Enter the usable context explicitly before saving; this endpoint did not advertise a limit. " : ""}This was a small inference check; full context and tools remain unverified. Nothing was saved.`
          : `Connection not verified: ${result.next_step} Nothing was saved.`;
      } catch { if (active && current === epoch) feedback.textContent = "Connection check could not be confirmed. Nothing was saved. Inspect the endpoint and account before trying again."; }
      finally { if (current === epoch) { busy = false; updateControls(); } }
    }
    function uniqueName(prefix) {
      const name = String(makeIdentity(prefix)).replace(/[^A-Za-z0-9._-]/g, "-").slice(0, 64);
      if (!/^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/.test(name)) throw new Error("Could not create a setup identity.");
      return name;
    }
    function createPlan() {
      const settings = structuredClone(snapshot.harness.saved.settings);
      let route = snapshot.saved.routes.find(row => row.route_ref === saved.value);
      const isNew = saved.value === "new";
      let key = null;
      if (isNew) {
        if (snapshot.saved.routes.length >= 32) throw new Error("The saved connection limit is reached. Review connections in Advanced settings.");
        const base = canonicalEndpoint(endpoint.value);
        let url;
        try { url = new URL(base); } catch { throw new Error("Enter a valid API base URL."); }
        if (/[{}]|%7[bd]/i.test(endpoint.value) || /[{}]|%7[bd]/i.test(base)) throw new Error(kind.value === "cloudflare" ? "Enter your Cloudflare account ID before continuing." : "Replace placeholder values in the API base URL before continuing.");
        if (base.length > 2048 || /\s/.test(base) || !["http:", "https:"].includes(url.protocol) || url.username || url.password || url.search || url.hash) throw new Error("Use an HTTP or HTTPS API URL without credentials, query or fragment.");
        if (!/^[a-z0-9][a-z0-9._-]{0,63}$/.test(provider.value)) throw new Error("Enter a short lowercase provider name.");
        const modelId = model.value.trim(), tokens = Number(context.value);
        if (!modelId || modelId.length > 512 || /[\u0000-\u001f\u007f]/.test(modelId)) throw new Error("Enter the model ID or use Find available models before saving.");
        if (!Number.isSafeInteger(tokens) || tokens < 512 || tokens > 2097152) throw new Error("Context size must be a whole number from 512 to 2097152.");
        if (contextNeedsInput) throw new Error("Enter the usable context explicitly before saving.");
        let credential = keyChoice.value === "none" ? null : keyChoice.value;
        if (credential === "new") {
          if (snapshot.credentials.length >= 128) throw new Error("The saved key limit is reached. Review keys in Advanced settings.");
          if (url.protocol !== "https:") throw new Error("A saved API key requires HTTPS. Use no key for a local server or configure a secure endpoint.");
          const pastedKey = pastedApiKey(secret.value);
          if (!pastedKey || pastedKey.includes("\0") || new TextEncoder().encode(pastedKey).length > 16384) throw new Error("Enter an API key of at most 16 KiB without null characters.");
          const nickname = uniqueName("connect-key"); credential = `${provider.value}:${nickname}`;
          if (snapshot.credentials.some(row => row.credential_ref === credential)) throw new Error("A setup key name already exists. Refresh before trying again.");
          key = { kind: "key", ref: credential, provider: provider.value, nickname, base_url: base, state: "ready" };
        } else if (credential && !snapshot.credentials.some(row => row.credential_ref === credential && row.provider === provider.value && row.base_url === base)) throw new Error("Select a key matching this provider and API URL.");
        route = { route_ref: `endpoint:${uniqueName("connection")}`, provider_id: provider.value, endpoint: base, model: modelId,
          usage_policy: usage.value, privacy: kind.value === "local" ? "local_only" : "remote_allowed", context_tokens: tokens, capacity: 1, credential_ref: credential, timeout_seconds: 120, ...endpointTransport() };
        const output = discovered.find(row => row.id === modelId)?.max_output_tokens
          ?? (lastCheck?.result.model === modelId ? lastCheck.result.advertised_max_output_tokens : null);
        if (output != null) route.max_output_tokens = output;
        if (snapshot.saved.routes.some(row => row.route_ref === route.route_ref)) throw new Error("A connection name already exists. Refresh before trying again.");
      }
      if (!route) throw new Error("Choose an existing connection or add one.");
      route = structuredClone(route);
      const steps = []; let revision = snapshot.harness.saved.revision;
      const needed = Math.max(2, (settings.background_slots ?? 1) + 1);
      if (limitFor(snapshot.provider_limits, route.provider_id) < needed) {
        settings.provider_limits[route.provider_id] = Math.max(needed, limitFor(settings.provider_limits, route.provider_id));
        steps.push({ kind: "budget", body: { action: "endpoints.harness_save", settings: structuredClone(settings), expected_revision: revision++, command_id: makeIdentity("connect-budget") } });
      }
      if (key) steps.push(key);
      if (isNew) steps.push({ kind: "route", body: { action: "endpoints.update", route, expected_revision: snapshot.saved.revision, command_id: makeIdentity("connect-route") } });
      if (isNew) {
        const windowMessage = smallWindow(route.context_tokens, lastCheck?.result.minimum_chat_tokens ?? snapshot.draft_minimum_chat_tokens);
        if (windowMessage) return { steps, index: 0, route, windowMessage };
      }
      delete settings.cli.worker; delete settings.primary_local_setup; settings.primary_route_ref = route.route_ref;
      steps.push({ kind: "primary", body: { action: "endpoints.harness_save", settings, expected_revision: revision, command_id: makeIdentity("connect-primary") } });
      return { steps, index: 0, route };
    }
    async function saveConnection() {
      if (!active || busy || save.disabled) return;
      try { plan ||= createPlan(); } catch (error) { feedback.textContent = error.message; return; }
      const current = ++epoch; busy = true; updateControls();
      let completionMessage = null, primaryReceipt;
      try {
        while (plan.index < plan.steps.length) {
          const step = plan.steps[plan.index];
          const key = step.kind === "key" ? pastedApiKey(secret.value) : null;
          if (step.kind === "key" && !key) { feedback.textContent = "Enter the API key to continue. Earlier setup steps remain saved."; return; }
          const body = step.kind === "key" ? { action: "endpoints.credential_save", provider: step.provider, nickname: step.nickname,
            base_url: step.base_url, secret: key, expected_version: null } : step.body;
          step.state = step.kind === "key" ? "uncertain-key" : "unconfirmed";
          if (step.kind === "key") secret.value = "";
          feedback.textContent = `Saving ${step.kind === "budget" ? "request budget" : step.kind === "key" ? "API key" : step.kind === "route" ? "connection" : "primary model choice"}...`;
          let result;
          try { result = await request(body, true); }
          finally { if (step.kind === "key") body.secret = ""; }
          if (!active || current !== epoch) return;
          if (result?.schema_version !== 1) throw new Error("invalid receipt");
          if (step.kind === "key") {
            if (result.secret_included !== false || result.credential?.credential_ref !== step.ref || result.credential.provider !== step.provider || result.credential.base_url !== step.base_url || typeof result.credential.version !== "string") throw new Error("invalid key receipt");
          } else {
            if (result.saved?.revision !== body.expected_revision + 1) throw new Error("invalid revision");
            if (step.kind === "route") {
              if (!result.saved.routes?.some(row => ROUTE_FIELDS.every(field => same(row[field], body.route[field])))) throw new Error("invalid route receipt");
            } else if (!same(result.saved.settings, body.settings)) throw new Error("invalid settings receipt");
          }
          if (step.kind === "primary") primaryReceipt = result;
          plan.index += 1;
        }
        const windowMessage = plan.windowMessage;
        preferredRoute = plan.route.route_ref; plan = null; needsRefresh = true;
        completionMessage = windowMessage ? windowMessage + " Connection saved for other roles." : primarySaveMessage(primaryReceipt);
        feedback.textContent = completionMessage;
      } catch (error) {
        if (!active || current !== epoch) return;
        const step = plan.steps[plan.index];
        if (error.code === "models.endpoints.chat_window") {
          preferredRoute = plan.route.route_ref; plan = null; needsRefresh = true;
          completionMessage = error.message + " The connection is saved for other roles.";
        } else if (step.kind === "key") feedback.textContent = "Key save could not be confirmed. Refresh saved status before continuing. The key has been cleared and will not be resubmitted automatically.";
        else if (NO_EFFECT.has(error.code)) {
          if (plan.steps.slice(0, plan.index).some(row => row.kind === "route")) preferredRoute = plan.route.route_ref;
          preferredKey = plan.steps.slice(0, plan.index).find(row => row.kind === "key")?.ref || null;
          plan = null; needsRefresh = true; feedback.textContent = "This step was not saved. Earlier successful steps remain saved. Refresh status and review the connection before trying again.";
        } else feedback.textContent = "The save result needs checking. Check save uses the same request; completed steps will not run again.";
      } finally { if (current === epoch) { busy = false; updateControls(); if (completionMessage) await readStatus(completionMessage); } }
    }
    readStatus();
    return { onProductState() {},
      suspend() { clearTimeout(primaryPoll); setupOptions.suspend(); active = false; epoch += 1; busy = false; secret.value = ""; for (const controller of controllers) controller.abort(); updateControls(); },
      resume() { if (!disposed) { active = true; setupOptions.resume(); readStatus(); } },
      dispose() { clearTimeout(primaryPoll); setupOptions.dispose(); disposed = true; active = false; epoch += 1; secret.value = ""; for (const controller of controllers) controller.abort(); },
    };
  };
}
