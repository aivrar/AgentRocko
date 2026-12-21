"use strict";
import { cliModelRows, cliReasoningLevels, waitingForPrimary } from "./setup-options.js";

/** GC: the Windows guardian answered this ask: its options.status is newer than the one read before asking, and its
 * last answer is for this option. The request file is gone before the person answers, so that alone says nothing. */
export function guardianAnswered(before, read, option) {
  const parseNs = value => (typeof value === "string" && /^[0-9]{1,24}$/.test(value) ? BigInt(value) : null);
  const nextNs = parseNs(read?.written_at_ns);
  const prevNs = before === null ? null : parseNs(before);
  if (before !== null && prevNs === null) return false;
  return Boolean(read?.available && !read.pending && nextNs !== null
    && (prevNs === null || nextNs > prevNs)
    && read.last?.option === option);
}

/** GC: when the guardian confirmed the state shown, " (as of HH:MM)" in local time; "" when it never wrote one. */
export function confirmedAsOf(writtenAtNs) {
  if (typeof writtenAtNs !== "string" || !/^[0-9]{1,24}$/.test(writtenAtNs)) return "";
  const when = new Date(Number(BigInt(writtenAtNs) / 1000000n));
  if (Number.isNaN(when.getTime())) return "";
  const two = number => String(number).padStart(2, "0");
  return ` (as of ${two(when.getHours())}:${two(when.getMinutes())})`;
}

/** The owner (2026-11-24): a saved harness setting applies at once unless the server names it as waiting for a
 * restart. `fields` is the server's restart_fields; without it (an older server) the old words stay. */
// reasons (optional): {field: why it has not applied yet}, from the server's not_applied; shown beside the field.
export function harnessRestartWords(fields, saved, reasons) {
  if (!Array.isArray(fields)) return saved ? "Changes apply on restart." : "Saved harness changes are waiting for a restart.";
  if (!fields.length) return saved ? "They apply now; no restart needed." : "Harness settings loaded.";
  const why = reasons && typeof reasons === "object" ? reasons : {};
  const named = fields.map(field => typeof why[field] === "string" && why[field] ? `${field} (not applied yet: ${why[field]})` : field);
  return `${saved ? "These wait for a restart" : "Saved changes waiting for a restart"}: ${named.join(", ")}.${saved ? " The rest apply now." : ""}`;
}

// Track 6: a pasted key often carries a stray space or tab at either end, which a provider then refuses (401).
// Only those are trimmed; a CR, LF or other control character stays in so the server refuses it as before.
export function pastedApiKey(value) {
  return String(value ?? "").replace(/^[ \t]+|[ \t]+$/g, "");
}

export function createEndpointSettingsRenderer({ panel, applicationClient, makeIdentity, documentRef = globalThis.document }) {
  return function renderEndpointSettings() {
    let active = true;
    let disposed = false;
    let busy = false;
    let epoch = 0;
    let snapshot = null;
    let formRevision = null;
    let dirty = false;
    let outputEdited = false;
    let keyChosen = false;  // Source337a: the person chose in the Saved credential field since the connection was selected.
    let pending = null;
    let selectAfterRead = null;
    const controllers = new Set();
    const fields = {}, tips = {};
    const keyFields = {};
    let keyVersion = null;
    let keyDirty = false;
    let keyAfterRead = null;
    let harnessRevision = null;
    let harnessDraft = null;
    let harnessDirty = false;
    let harnessPending = null;
    let customChatBudget = false;
    const el = (tag, className = "", text = "") => {
      const node = documentRef.createElement(tag);
      node.className = className;
      node.textContent = text;
      return node;
    };
    const root = el("section", "models-runtime-stack endpoint-settings");
    const header = el("section", "panel");
    const feedback = el("p", "inline-notice", "Reading saved connections…");
    feedback.setAttribute("role", "status");
    feedback.setAttribute("aria-live", "polite");
    const summary = el("p");
    const button = (label, action) => {
      const node = el("button", "button secondary", label);
      node.type = "button";
      node.addEventListener("click", action);
      return node;
    };
    const refresh = button("Refresh", () => readStatus());
    header.append(el("h2", "", "API connections"),
      el("p", "", "Save models hosted by OpenRouter, LM Studio, or another compatible API. New hosted connections can become available immediately. Some changes to the chat model's direct connection can apply when current work finishes. Shared and bridged key changes, changes to other existing connections, and resource limit changes apply on restart."),
      summary, refresh, feedback);
    const form = el("section", "panel models-runtime-stack");
    const picker = el("select", "creator-input");
    picker.setAttribute("aria-label", "Saved connection");
    const controls = el("div", "creator-form-grid two");
    const help = el("p");
    function field(key, label, type, hint) {
      const container = el("label", "creator-field");
      const control = el(type === "select" ? "select" : "input", "creator-input");
      if (type !== "select") control.type = type;
      control.setAttribute("aria-label", label);
      control.dataset.focusKey = `models.connections.${key}`;
      const tip = el("small", "creator-field-help", hint);
      container.append(el("span", "creator-field-label", label), control, tip);
      controls.append(container);
      fields[key] = control;
      tips[key] = tip;
      control.addEventListener(type === "select" ? "change" : "input", () => {
        dirty = true;
        if (key === "max_output_tokens") outputEdited = true;
        if (key === "credential_ref") keyChosen = true;
        if (key === "provider_id") showProviderLimit();
        if (key === "provider_id" && ["agent-rocko-local", "lmstudio"].includes(provider.value)) reasoning.value = "";
        if (["provider_id", "endpoint", "privacy", "credential_ref"].includes(key)) syncConnectionChoices();
        enable();
      });
      return control;
    }
    function option(select, value, text) {
      const node = el("option", "", text);
      node.value = value;
      select.append(node);
    }
    field("route_ref", "Connection ID", "text", "A stable name, such as endpoint:assistant.").maxLength = 200;
    const provider = field("provider_id", "Provider", "select", "Choose a provider. Add its request limit in Harness startup on this page if it is missing.");
    field("endpoint", "Base URL", "url", "For example https://openrouter.ai/api/v1 or your LM Studio server /v1 URL.").maxLength = 2048;
    field("windows_python", "API Windows Python path", "text", "Optional WSL bridge for a local-only HTTP Windows loopback API. Leave blank for direct access. You manage the server's model and loaded context; this setting does not load or unload it.").maxLength = 4096;
    field("model", "Model ID", "text", "Use a model ID listed by this API.").maxLength = 512;
    const privacy = field("privacy", "Privacy", "select", "Local only restricts the route to local endpoints.");
    option(privacy, "remote_allowed", "Remote allowed");
    option(privacy, "local_only", "Local only");
    const credential = field("credential_ref", "Saved credential", "select", "The saved key must match this provider and exact base URL. No key is stored in these settings.");
    const usage = field("usage_policy", "Account usage", "select", "Your declaration, not a verified balance. Free/trial routes avoid repeated 429 attempts; configure explicit backups in the workflow.");
    for (const [value, label] of [["unknown", "Unknown"], ["free_tier", "Free tier"], ["trial", "Limited trial"], ["metered", "Metered / paid"]]) option(usage, value, label);
    const reasoning = field("reasoning_effort", "Reasoning effort", "select", "Applies to OpenAI-compatible endpoints that accept reasoning_effort; DeepSeek only on its official https://api.deepseek.com API. Not used for local/LM Studio routes. Off supports agent tools. Explicit Low/High/Maximum currently support text-only requests; tool continuity is not qualified. Provider default preserves existing behavior. Reasoning shares the response token budget.");
    for (const [value, label] of [["", "Provider default"], ["none", "Off"], ["low", "Low"], ["high", "High"], ["max", "Maximum"]]) option(reasoning, value, label);
    const context = field("context_tokens", "Context tokens", "number", "Includes messages, tools and the answer. Match the model's actual loaded context.");
    context.step = "1";
    const output = field("max_output_tokens", "Model output limit", "number", "Maximum reply tokens advertised for this model. Leave blank when unknown.");
    output.min = "1"; output.max = "2147483647"; output.step = "1";
    const capacity = field("capacity", "Concurrent requests", "number", "Requests allowed at once on this connection. The shared provider budget also applies.");
    capacity.step = "1";
    const timeout = field("timeout_seconds", "Request timeout (seconds)", "number", "The task deadline can stop a request sooner.");
    timeout.step = "0.1";
    // Limits piece: a route's bounds come from the server's status (limits), the one copy of them.
    function applyRouteLimits(limits) {
      const pair = (value) => Array.isArray(value) && value.length === 2 && value.every(Number.isFinite) && value[0] <= value[1];
      if (!limits || !Number.isSafeInteger(limits.routes) || limits.routes < 1 ||
          !pair(limits.context_tokens) || !pair(limits.capacity) || !pair(limits.timeout_seconds)) return false;
      for (const [control, [low, high]] of [[context, limits.context_tokens], [capacity, limits.capacity], [timeout, limits.timeout_seconds]]) {
        control.min = String(low); control.max = String(high);
      }
      tips.timeout_seconds.textContent = `${limits.timeout_seconds[0]}–${limits.timeout_seconds[1]} seconds. The task deadline can stop a request sooner.`;
      return true;
    }
    const save = button("Save connection", () => write("endpoints.update"));
    save.className = "button primary";
    const remove = button("Remove saved connection", () => write("endpoints.remove"));
    const selection = el("label", "creator-field");
    selection.append(el("span", "creator-field-label", "Saved connection"), picker);
    const actions = el("div", "creator-actions");
    const discoverOutput = button("Read advertised output limit", async () => {
      if (!active || busy || discoverOutput.disabled) return;
      const current = ++epoch;
      busy = true; enable();
      try {
        const body = { action: "endpoints.models", provider_id: provider.value, endpoint: fields.endpoint.value.trim(),
          privacy: privacy.value, credential_ref: credential.value || null };
        if (!linuxHost() && !fields.windows_python.parentNode.hidden && fields.windows_python.value.trim()) {
          body.transport = { kind: "windows_loopback", windows_python: fields.windows_python.value.trim() };
        }
        const catalog = await request(body, true);
        if (!active || current !== epoch) return;
        if (catalog?.verification !== "advertised_only" || catalog.provider_id !== body.provider_id ||
            baseUrl(catalog.endpoint) !== baseUrl(body.endpoint) || !Array.isArray(catalog.models)) throw new Error();
        const limit = catalog.models.find(row => row.id === fields.model.value.trim())?.max_output_tokens;
        if (limit == null) { say("No output limit was advertised for this model."); return; }
        if (!Number.isSafeInteger(limit) || limit < 1 || limit > 2147483647) throw new Error();
        output.value = String(limit); dirty = true;
        say("Advertised output limit loaded. Save the connection to use it.");
      } catch { if (active && current === epoch) say("Could not read this model's advertised output limit."); }
      finally { if (current === epoch) { busy = false; enable(); } }
    });
    actions.append(discoverOutput, save, remove);
    form.append(selection, controls, help, actions);
    const keyEditor = el("details", "panel models-runtime-stack");
    keyEditor.append(el("summary", "", "API keys"),
      el("p", "", "Store keys in Rocko's encrypted vault. Agents use the saved key names."));
    const keyPicker = el("select", "creator-input");
    keyPicker.setAttribute("aria-label", "Key to manage");
    const keySelection = el("label", "creator-field");
    keySelection.append(el("span", "creator-field-label", "Key to manage"), keyPicker);
    const keyControls = el("div", "creator-form-grid two");
    for (const [name, label, type, hint, maximum] of [
      ["provider", "Key provider", "text", "For example openrouter. Match the connection's provider.", 64],
      ["nickname", "Key name", "text", "A short name such as personal or work.", 64],
      ["base_url", "Key base URL", "url", "Exact API address, such as https://openrouter.ai/api/v1.", 2048],
      ["secret", "API key", "password", "Enter a new key to add or replace it.", 16384],
    ]) {
      const wrapper = el("label", "creator-field");
      const input = el("input", "creator-input");
      input.type = type; input.maxLength = maximum;
      input.setAttribute("aria-label", label);
      input.autocomplete = "off"; input.spellcheck = false;
      keyFields[name] = input;
      input.addEventListener("input", () => { keyDirty = true; enable(); });
      wrapper.append(el("span", "creator-field-label", label), input,
        el("small", "creator-field-help", hint));
      keyControls.append(wrapper);
    }
    const keyFeedback = el("p", "inline-notice");
    keyFeedback.setAttribute("role", "status");
    keyFeedback.setAttribute("aria-live", "polite");
    const saveKey = button("Save key", () => writeKey(false));
    const removeKey = button("Remove key", () => writeKey(true));
    const keyActions = el("div", "creator-actions");
    keyActions.append(saveKey, removeKey);
    keyEditor.append(keySelection, keyControls, keyActions, keyFeedback);
    keyPicker.addEventListener("change", () => selectKey(keyPicker.value));
    const harnessEditor = el("details", "panel models-runtime-stack");
    const harnessSummary = el("p");
    const harnessControls = el("div", "models-runtime-stack");
    const harnessFeedback = el("p", "inline-notice");
    harnessFeedback.setAttribute("role", "status");
    harnessFeedback.setAttribute("aria-live", "polite");
    const saveHarness = button("Save harness settings", () => writeHarness());
    const saveHarnessHint = el("span", "inline-notice");
    const harnessActions = el("div", "creator-actions");
    harnessActions.append(saveHarness, saveHarnessHint);
    const reloadHarness = button("Reload saved harness settings", () => {
      if (!active || busy || harnessPending) return;
      harnessDirty = false; readStatus();
    });
    harnessEditor.append(el("summary", "", "Harness startup"),
      el("p", "", "Choose coding and review models, shared limits and the LM Studio connection. Most settings apply when saved; the primary chat model applies when current work finishes. A save names any setting that waits for a restart."),
      harnessSummary, harnessControls, harnessActions, reloadHarness, harnessFeedback);
    // GC (baby step 7): the Windows guardian's two options. Each button asks the guardian; it confirms with the
    // person in Windows, and this panel shows only what the guardian confirmed.
    const startEditor = el("details", "panel models-runtime-stack");
    const startFeedback = el("p", "inline-notice");
    startFeedback.setAttribute("role", "status");
    startFeedback.setAttribute("aria-live", "polite");
    startEditor.append(el("summary", "", "Windows start options"),
      el("p", "", "Only you change these, here. The Windows guardian asks you to confirm and reports what Windows holds."));
    const startRows = {};
    for (const [key, option, label, hint] of [
      ["approve_once", "approve-once", "Approve once",
        "Off, the default: Windows asks your permission each time Agent Rocko connects its disks. On: Windows asks you " +
        "once now; after that the disks connect without asking. Turning it on puts a small program in " +
        "C:\\Program Files\\Agent Rocko and a Windows task; turning it off removes both (Windows asks once more). " +
        "If the task goes missing or is changed, Windows simply asks as before."],
      ["start_with_windows", "start-with-windows", "Start with Windows",
        "Off, the default. On: Agent Rocko starts when you sign in to Windows and comes back by itself if it stops " +
        "unexpectedly (up to 3 times in 10 minutes). It never restarts after you shut it down, and it stays stopped in " +
        "safe mode. You can also turn it off in Task Manager's Startup tab."]]) {
      const state = el("p", "", "Reading…");
      const named = label.charAt(0).toLowerCase() + label.slice(1);  // "approve once", "start with Windows"
      const on = button(`Turn ${named} on`, () => askGuardian(option, "on"));
      const off = button(`Turn ${named} off`, () => askGuardian(option, "off"));
      const actions = el("div", "creator-actions");
      actions.append(on, off);
      const wrapper = el("section", "models-runtime-stack");
      wrapper.append(el("h3", "", label), el("small", "creator-field-help", hint), state, actions);
      startEditor.append(wrapper);
      startRows[key] = { state, on, off };
    }
    startEditor.append(startFeedback);
    // Linux portable: a Linux host has no Windows guardian and no Windows Python bridge, so both stay hidden and the
    // guardian is never asked. The host is known once the UI session is open; each read checks it again.
    const linuxHost = () => applicationClient.hostPlatform?.() === "linux";
    function applyHostPlatform() {
      startEditor.hidden = linuxHost();
      if (linuxHost()) fields.windows_python.parentNode.hidden = true;
      return startEditor.hidden;
    }
    startEditor.hidden = linuxHost() || typeof applicationClient.readHostPlatform === "function";
    let startAsking = false;
    const confirmedWords = {
      off: "Off.", ready: "On, confirmed by the Windows guardian.",
      missing: "On, but Windows no longer holds it. Turn it off and on to repair.",
      changed: "On, but it was changed in Windows. Turn it off and on to repair.",
      "turned-off-in-windows": "Turned off in Task Manager's Startup tab." };
    function showStartOptions(value) {
      for (const [key, row] of Object.entries(startRows)) {
        const option = value?.available ? value[key] : null;
        row.state.textContent = !value?.available ? (value?.reason || "Not available in this session.")
          : (confirmedWords[option?.confirmed] || "Off.") + confirmedAsOf(value.written_at_ns);
        row.on.disabled = !value?.available || startAsking || option?.on === true;
        row.off.disabled = !value?.available || startAsking || option?.chosen !== "on";
      }
      if (value?.available && value.pending) startFeedback.textContent = "Waiting for the Windows guardian to take your request…";
    }
    async function readStartOptions() {
      try {
        await applicationClient.readHostPlatform?.();
        if (!active || applyHostPlatform()) return null;
        const value = await request({ action: "endpoints.guardian_options" }, false);
        if (applyHostPlatform()) return null;
        if (active) showStartOptions(value);
        return value;
      } catch (error) {
        if (active) startFeedback.textContent = error.message || "Could not read the Windows start options.";
        return null;
      }
    }
    let guardianTimer = null;
    let guardianResolve = null;
    function cancelGuardianWait() {
      if (guardianTimer !== null) clearTimeout(guardianTimer);
      guardianTimer = null;
      const resolve = guardianResolve;
      guardianResolve = null;
      resolve?.();
    }
    async function askGuardian(option, value) {
      if (!active || startAsking || startEditor.hidden) return;
      const myEpoch = epoch;
      startAsking = true;
      for (const row of Object.values(startRows)) row.on.disabled = row.off.disabled = true;
      startFeedback.textContent = "Asked the Windows guardian. Answer its question in Windows; this shows what it confirms.";
      try {
        // The guardian's last answer before this ask: only a newer one for this option is the answer.
        const baseline = await readStartOptions();
        if (!active || myEpoch !== epoch || linuxHost()) return;
        if (!baseline?.available) {
          startFeedback.textContent = baseline?.reason || "Could not confirm the Windows guardian status before asking.";
          return;
        }
        const before = baseline.written_at_ns ?? null;
        await request({ action: "endpoints.guardian_option", option, value }, true);
        // The guardian answers once the person has: read its confirmed state for up to 5 minutes.
        for (let round = 0; round < 100; round += 1) {
          if (!active || myEpoch !== epoch) break;
          await new Promise(resolve => {
            guardianResolve = resolve;
            guardianTimer = setTimeout(cancelGuardianWait, 3000);
          });
          if (!active || myEpoch !== epoch) break;
          const read = await readStartOptions();
          if (!active || myEpoch !== epoch) break;
          if (guardianAnswered(before, read, option)) {
            startFeedback.textContent = `The Windows guardian answered: ${read.last.outcome}.`;
            break;
          }
        }
      } catch (error) {
        if (active && myEpoch === epoch) {
          startFeedback.textContent = error.message || "The request did not reach the Windows guardian.";
        }
      } finally {
        if (myEpoch === epoch) {
          startAsking = false;
          if (active) await readStartOptions();
        }
      }
    }
    root.append(header, keyEditor, harnessEditor, startEditor, form);
    panel().replaceChildren(root);
    picker.addEventListener("change", () => selectRoute(picker.value));
    keyEditor.addEventListener("toggle", () => { if (keyEditor.open && !keyDirty && !keyPicker.value) selectKey(""); });

    function baseUrl(value) {
      try { const url = new URL(value); return url.href.replace(/\/$/, ""); } catch { return null; }
    }
    function matchingCredential(row) {
      const address = fields.endpoint.value.trim(), target = baseUrl(address);
      return row.provider === provider.value && (!address || (target !== null && baseUrl(row.base_url) === target));
    }
    function syncConnectionChoices(selected = credential.value) {
      const rows = (snapshot?.credentials || []).filter(matchingCredential);
      credential.replaceChildren(); option(credential, "", "No API key");
      for (const row of rows) option(credential, row.credential_ref, row.nickname || row.credential_ref);
      if (selected && !rows.some(row => row.credential_ref === selected)) {
        option(credential, selected, `${selected} (does not match this provider or address)`);
        credential.children[credential.children.length - 1].disabled = true;
      }
      credential.value = selected || "";
      credential.parentNode.children[2].textContent = rows.length
        ? "Only saved keys for this provider and API address are shown."
        : "No saved key matches this provider and address. Add one under API keys, or choose No API key if the server needs none.";
      let bridgeAllowed = false;
      try { const url = new URL(fields.endpoint.value); bridgeAllowed = privacy.value === "local_only" && url.protocol === "http:" && ["127.0.0.1", "localhost"].includes(url.hostname); } catch { /* Incomplete address. */ }
      fields.windows_python.parentNode.hidden = !bridgeAllowed || linuxHost();
    }

    function say(text) { if (active) feedback.textContent = text; }
    function showProviderLimit() {
      const slots = snapshot?.provider_limits?.[provider.value];
      help.textContent = Number.isSafeInteger(slots)
        ? `Shared provider limit: ${slots} simultaneous requests across all its connections.`
        : "This provider needs a configured request budget before it can be saved.";
      const running = snapshot?.restart_required ? null : snapshot?.running_routes?.find(row => row.route_ref === picker.value);
      const quota = running?.rate_limits;
      if (quota) {
        help.textContent += " Last response headers:";
        for (const [key, label] of [["remaining_requests", "remaining requests"], ["remaining_tokens", "remaining tokens"], ["limit_tokens", "token limit"]]) {
          if (Number.isSafeInteger(quota[key])) help.textContent += ` ${label} ${quota[key]};`;
        }
        help.textContent += " this is an observed rate allowance, not a monetary balance.";
      }
      if (running?.cooldown_seconds > 0) help.textContent += ` This free/trial route is backing off for about ${Math.ceil(running.cooldown_seconds)} seconds.`;
      if (running?.held_note) help.textContent += ` This login is ${running.held_note}.`;
      if (running?.account_note) help.textContent += ` Account: ${running.account_note}.`;
    }
    function enable() {
      const editable = active && !busy && snapshot?.available === true && !pending && !harnessPending;
      for (const control of Object.values(fields)) control.disabled = !editable;
      reasoning.disabled = !editable || ["agent-rocko-local", "lmstudio"].includes(provider.value);
      picker.disabled = !editable;
      const selectedKey = snapshot?.credentials?.find(row => row.credential_ref === credential.value);
      const mismatchedKey = Boolean(credential.value && (!selectedKey || !matchingCredential(selectedKey)));
      const pendingRemove = pending?.action === "endpoints.remove";
      const pendingSave = Boolean(pending) && !pendingRemove;
      save.disabled = !active || busy || Boolean(harnessPending) || !snapshot?.available || pendingRemove || (!pendingSave && (!dirty || mismatchedKey));
      save.title = mismatchedKey && !pending ? "Choose a matching API key, or No API key, before saving." : "";
      save.textContent = busy && pendingSave ? "Saving…" : pendingSave ? "Check save" : "Save connection";
      discoverOutput.disabled = !editable || mismatchedKey || !fields.endpoint.value || !fields.model.value;
      remove.disabled = !active || busy || Boolean(harnessPending) || !snapshot?.available || pendingSave || (!pendingRemove && (!picker.value || dirty));
      remove.textContent = busy && pendingRemove ? "Removing…" : pendingRemove ? "Check remove" : "Remove saved connection";
      refresh.disabled = !active || busy;
      for (const input of Object.values(keyFields)) input.disabled = !editable;
      keyPicker.disabled = !editable;
      keyFields.provider.disabled = keyFields.nickname.disabled = !editable || Boolean(keyPicker.value);
      saveKey.disabled = !editable || !pastedApiKey(keyFields.secret.value) || !keyFields.provider.value || !keyFields.nickname.value || !keyFields.base_url.value;
      removeKey.disabled = !editable || !keyPicker.value || keyDirty;
      form.setAttribute("aria-busy", String(busy));
      keyEditor.setAttribute("aria-busy", String(busy));
      for (const control of harnessControls.querySelectorAll("input")) control.disabled = !editable;
      for (const control of harnessControls.querySelectorAll("select")) control.disabled = !editable || control.dataset.setAtLaunch === "true";
      for (const control of harnessControls.querySelectorAll("button")) control.disabled = !editable;
      saveHarness.disabled = !active || busy || Boolean(pending) || !snapshot?.harness || (!harnessDirty && !harnessPending);
      saveHarness.textContent = harnessPending ? "Check harness save" : "Save harness settings";
      saveHarness.title = saveHarness.disabled && !harnessDirty && !harnessPending && !busy && snapshot?.harness ? "Change a setting above to enable saving." : "";
      saveHarnessHint.textContent = saveHarness.title;
      saveHarnessHint.hidden = !saveHarness.title;
      reloadHarness.disabled = !active || busy || Boolean(harnessPending) || !snapshot?.harness;
    }
    function selectKey(ref) {
      const row = snapshot?.credentials?.find((item) => item.credential_ref === ref);
      keyPicker.value = row ? ref : "";
      keyFields.provider.value = row?.provider || provider.value || "openrouter";
      keyFields.nickname.value = row?.nickname || "";
      keyFields.base_url.value = row?.base_url || fields.endpoint.value || "https://openrouter.ai/api/v1";
      keyFields.secret.value = "";
      keyVersion = row?.version ?? null;
      keyDirty = false;
      enable();
    }
    function selectRoute(ref) {
      if (!snapshot?.available || pending) return;
      const value = snapshot.saved.routes.find((row) => row.route_ref === ref) || {
        route_ref: "", provider_id: Object.hasOwn(snapshot.provider_limits, "openrouter") ? "openrouter" : "",
        endpoint: "", model: "", privacy: "remote_allowed", credential_ref: null,
        context_tokens: 16384, capacity: 1, timeout_seconds: 120
      };
      if (value.provider_id && !Object.hasOwn(snapshot.provider_limits, value.provider_id)) option(provider, value.provider_id, `${value.provider_id} (unavailable)`);
      if (value.credential_ref && !snapshot.credentials.some((row) => row.credential_ref === value.credential_ref)) option(credential, value.credential_ref, `${value.credential_ref} (unavailable)`);
      for (const [key, control] of Object.entries(fields)) control.value = String(value[key] ?? "");
      fields.windows_python.value = value.transport?.windows_python || "";
      usage.value = value.usage_policy || "unknown";
      picker.value = ref;
      formRevision = snapshot.saved.revision;
      dirty = keyChosen = outputEdited = false;
      showProviderLimit();
      // Source337a: the list is rebuilt for this connection's provider and address with its saved key chosen. Before,
      // the key was set while the list still held the previous connection's keys, so it fell to "No API key".
      syncConnectionChoices(value.credential_ref || "");
      enable();
    }
    function applyStatus(value) {
      if (!value || value.schema_version !== 1 || typeof value.available !== "boolean") throw new Error("Connection settings response is invalid.");
      if (!value.available) {
        snapshot = value;
        summary.textContent = "Saved connection settings are unavailable in this session.";
        return;
      }
      if (!Number.isSafeInteger(value.saved?.revision) || value.saved.revision < 0 ||
          !applyRouteLimits(value.limits) ||
          !Array.isArray(value.saved.routes) || value.saved.routes.length > value.limits.routes ||
          !Array.isArray(value.credentials) || value.credentials.length > 128 ||
          !value.provider_limits || typeof value.provider_limits !== "object") {
        throw new Error("Connection settings response is invalid.");
      }
      const chosen = selectAfterRead ?? picker.value;
      selectAfterRead = null;
      const providerValue = provider.value;
      const credentialValue = credential.value;
      snapshot = value;
      if (value.harness) {
        if (!harnessDirty && !harnessPending) {
          harnessRevision = value.harness.saved.revision;
          harnessDraft = structuredClone(value.harness.saved.settings);
          renderHarnessDraft();
        }
        harnessSummary.textContent = value.harness.error || (value.harness.overridden.length
          ? `Launch settings override: ${value.harness.overridden.join(", ")}. Saved choices remain available for a launch without those overrides.`
          : value.harness.primary?.apply_reason ? value.harness.primary.apply_reason
          : value.harness.primary?.apply_mode === "when_idle" ? waitingForPrimary
          : value.harness.restart_required ? harnessRestartWords(value.harness.restart_fields, false, value.harness.not_applied) : "Harness settings loaded.");
      }
      picker.replaceChildren(); option(picker, "", "New connection");
      for (const row of value.saved.routes) option(picker, row.route_ref, `${row.route_ref} · ${row.model}`);
      provider.replaceChildren(); option(provider, "", "Choose a provider");
      for (const [name, slots] of Object.entries(value.provider_limits)) {
        if (Number.isSafeInteger(slots) && slots > 0) option(provider, name, name);
      }
      credential.replaceChildren(); option(credential, "", "No credential");
      for (const row of value.credentials) option(credential, row.credential_ref, row.credential_ref);
      const chosenKey = keyAfterRead ?? keyPicker.value;
      keyAfterRead = null;
      keyPicker.replaceChildren(); option(keyPicker, "", "New key");
      for (const row of value.credentials) option(keyPicker, row.credential_ref, row.credential_ref);
      if (keyDirty) keyPicker.value = chosenKey;
      else selectKey(chosenKey);
      if (dirty || pending) {
        if (providerValue && !Object.hasOwn(value.provider_limits, providerValue)) option(provider, providerValue, `${providerValue} (unavailable)`);
        if (credentialValue && !value.credentials.some((row) => row.credential_ref === credentialValue)) option(credential, credentialValue, `${credentialValue} (unavailable)`);
        picker.value = chosen; provider.value = providerValue; credential.value = credentialValue;
      } else selectRoute(value.saved.routes.some((row) => row.route_ref === chosen) ? chosen : "");
      summary.textContent = value.source === "startup_override"
        ? "A startup configuration overrides saved connections. Remove that override before restarting to use these settings."
        : value.apply_mode === "when_idle" && !value.restart_required ? waitingForPrimary
        : value.restart_required ? "Saved changes are waiting for a restart. Running work keeps its current connections."
          : "Saved connections match the running configuration.";
      if (value.load_error) summary.textContent += ` ${value.load_error}`;
      syncConnectionChoices();
      showProviderLimit();
    }
    async function request(body, effect) {
      const controller = new AbortController();
      controllers.add(controller);
      try {
        return await applicationClient.invoke("/models/fleet", { method: "POST", body,
          readOnly: !effect, timeoutMs: 15000, signal: controller.signal });
      } finally { controllers.delete(controller); }
    }
    async function readStatus(completionMessage = null) {
      if (!active || busy) return;
      const current = ++epoch;
      busy = true; enable();
      try {
        const value = await request({ action: "endpoints.status" }, false);
        if (!active || current !== epoch) return;
        applyHostPlatform();
        applyStatus(value);
        say(!value.available ? "Saved connection settings are unavailable in this session."
          : pending ? "Save outcome needs checking. Check save repeats the same request safely."
          : dirty ? "Settings refreshed. Your draft is preserved; reselect the saved connection to review newer values before replacing them."
            : completionMessage || "Connections loaded. No model was contacted.");
      } catch (error) {
        if (current === epoch) say(completionMessage
          ? `${completionMessage} Could not refresh settings: ${error.message || "connection unavailable"}`
          : error.message || "Could not read connections.");
      }
      finally { if (current === epoch) { busy = false; enable(); } }
    }
    async function write(action) {
      if (!active || busy || harnessPending || !snapshot?.available) return;
      if (pending && pending.action !== action) return;
      if (!pending) {
        if (action === "endpoints.remove" && (!picker.value || dirty)) return;
        const route = Object.fromEntries(Object.entries(fields).map(([key, control]) => [key, control.value]));
        if (route.max_output_tokens === "") {
          if (outputEdited) route.max_output_tokens = null;
          else delete route.max_output_tokens;
        }
        else {
          route.max_output_tokens = Number(route.max_output_tokens);
          if (!Number.isSafeInteger(route.max_output_tokens) || route.max_output_tokens < 1 || route.max_output_tokens > 2147483647) {
            say("Enter a whole model output limit from 1 to 2147483647, or leave it blank."); return;
          }
        }
        if (!route.reasoning_effort || ["agent-rocko-local", "lmstudio"].includes(route.provider_id)) delete route.reasoning_effort;
        for (const key of ["context_tokens", "capacity", "timeout_seconds"]) route[key] = Number(route[key]);
        // Source337a: a saved key is cleared only when the person chose "No API key"; else the save keeps it.
        const saved = snapshot.saved.routes.find((row) => row.route_ref === picker.value);
        route.credential_ref ||= (!keyChosen && saved?.route_ref === route.route_ref && saved.credential_ref) || null;
        const windowsPython = linuxHost() || fields.windows_python.parentNode.hidden ? "" : route.windows_python.trim();
        delete route.windows_python;
        if (windowsPython) route.transport = { kind: "windows_loopback", windows_python: windowsPython };
        pending = { action, expected_revision: formRevision, command_id: makeIdentity("endpoint-settings"),
          ...(action === "endpoints.remove" ? { route_ref: picker.value } : { route }) };
      }
      const current = ++epoch;
      let completionMessage = null;
      const removing = pending.action === "endpoints.remove";
      busy = true; enable(); say(removing ? "Removing saved connection…" : "Saving connection settings…");
      try {
        const result = await request(pending, true);
        if (!active || current !== epoch) return;
        if (result?.schema_version !== 1 || result.saved?.revision !== pending.expected_revision + 1) throw new Error(removing ? "Remove receipt is invalid." : "Save receipt is invalid.");
        selectAfterRead = pending.action === "endpoints.update" ? pending.route.route_ref : "";
        completionMessage = removing ? "Saved connection removed." : "Connection saved.";
        completionMessage += result.source === "startup_override"
          ? " The startup override remains active."
          : removing ? " A loaded connection remains available until restart."
            : result.primary_apply_reason ? " " + result.primary_apply_reason
            : result.apply_mode === "when_idle" ? " " + waitingForPrimary : result.apply_mode === "additive_live" ? " Available for future requests; running work keeps its connection." : " Changes apply on restart.";
        pending = null; dirty = false;
        say(completionMessage);
      } catch (error) {
        if (current !== epoch) return;
        if (["models.endpoints.invalid_request", "models.endpoints.chat_window", "models.endpoints.conflict", "models.endpoints.cancelled", "models.endpoints.unavailable", "models.endpoints.local_ui_required"].includes(error.code)) {
          pending = null;
          say(error.message || (removing ? "Saved connection was not removed." : "Connection settings were not saved."));
        } else say(removing ? "Remove outcome needs checking. Check remove repeats the same request safely." : "Save outcome needs checking. Check save repeats the same request safely.");
      } finally {
        if (current === epoch) {
          busy = false; enable();
          if (completionMessage) await readStatus(completionMessage);
        }
      }
    }
    async function writeKey(remove) {
      if (!active || busy || pending || !snapshot?.available || (remove ? removeKey.disabled : saveKey.disabled)) return;
      const current = ++epoch;
      const body = remove
        ? { action: "endpoints.credential_remove", credential_ref: keyPicker.value, expected_version: keyVersion }
        : { action: "endpoints.credential_save", ...Object.fromEntries(Object.entries(keyFields).map(([name, input]) => [name, name === "secret" ? pastedApiKey(input.value) : input.value])), expected_version: keyVersion };
      busy = true; enable();
      keyFields.secret.value = "";
      keyFeedback.textContent = remove ? "Removing key…" : "Saving key…";
      let confirmed = false;
      try {
        const result = await request(body, true);
        if (!active || current !== epoch) return;
        if (result?.schema_version !== 1 || result.secret_included !== false ||
            (remove ? result.removed !== true : typeof result.credential?.version !== "string")) {
          throw new Error("Key receipt is invalid.");
        }
        keyAfterRead = remove ? "" : result.credential.credential_ref;
        keyDirty = false;
        confirmed = true;
        const outcome = remove ? "Key removed." : "Key saved.";
        const detail = result.apply_mode === "live" ? (remove ? "" : "Available for new connections.")
          : result.apply_mode === "when_idle" ? "It will apply when the current task finishes."
            : result.apply_reason || "Restart Rocko to update running connections.";
        keyFeedback.textContent = detail ? `${outcome} ${detail}` : outcome;
      } catch (error) {
        if (active && current === epoch) keyFeedback.textContent = error.code === "models.endpoints.conflict"
          ? "This key changed. Refresh and reselect it before editing."
          : error.code === "models.endpoints.invalid_request" ? error.message
            : "Key change could not be confirmed. Refresh status before trying again.";
      } finally {
        // A key is never restored into a draft or retained for automatic retry.
        if (!remove) body.secret = "";
        if (current === epoch) {
          keyFields.secret.value = "";
          busy = false; enable();
          if (confirmed) await readStatus();
        }
      }
    }
    function renderHarnessDraft() {
      harnessControls.replaceChildren();
      const timeoutPreviews = [];
      function updateTimeoutPreviews() {
        const ceiling = Number(harnessDraft.model_timeout_seconds ?? 120);
        for (const { role, label, note } of timeoutPreviews) {
          const requested = Number(harnessDraft.cli[role]?.timeout_seconds ?? ceiling);
          note.textContent = Number.isFinite(ceiling) && ceiling >= 1 && ceiling <= 3600 &&
            Number.isFinite(requested) && requested >= 1 && requested <= 3600
            ? `Settings preview with launch defaults: ${label} calls use up to ${Math.min(ceiling, requested)} seconds. ` +
              "Launch overrides can change this; task and workflow deadlines may stop a call sooner."
            : "Enter timeout limits from 1 to 3600 seconds to preview the call limit.";
        }
      }
      function control(parent, label, type, value, hint, onChange, choices = []) {
        const wrapper = el("label", "creator-field");
        const input = el(type === "select" ? "select" : "input", "creator-input");
        input.setAttribute("aria-label", label);
        if (type === "select") for (const [key, name] of choices) option(input, key, name);
        else input.type = type;
        input.value = String(value);
        input.addEventListener(type === "select" ? "change" : "input", () => {
          onChange(input.value); harnessDirty = true; enable();
        });
        wrapper.append(el("span", "creator-field-label", label), input, el("small", "creator-field-help", hint));
        parent.append(wrapper);
        return input;
      }
      const limits = el("section", "models-runtime-stack");
      limits.append(el("h3", "", "Shared provider limits"));
      for (const [providerId, count] of Object.entries(harnessDraft.provider_limits)) {
        const row = el("div", "creator-actions");
        const input = control(row, `${providerId} requests`, "number", count,
          `Running limit: ${snapshot.running_provider_limits?.[providerId] ?? "not configured"}. Shared across all this provider's models.`,
          value => { harnessDraft.provider_limits[providerId] = Number(value); });
        input.min = "1"; input.max = "64"; input.step = "1";
        row.append(button(`Remove ${providerId} limit`, () => {
          delete harnessDraft.provider_limits[providerId]; harnessDirty = true; renderHarnessDraft(); enable();
        }));
        limits.append(row);
      }
      const addRow = el("div", "creator-actions");
      const providerName = el("input", "creator-input");
      providerName.setAttribute("aria-label", "Provider to limit"); providerName.placeholder = "openrouter or lmstudio";
      providerName.maxLength = 256;
      addRow.append(providerName, button("Add provider limit", () => {
        const id = providerName.value.trim();
        if (!/^[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$/.test(id) || Object.hasOwn(harnessDraft.provider_limits, id) || Object.keys(harnessDraft.provider_limits).length >= 64) {
          harnessFeedback.textContent = "Enter a new provider ID (up to 64 providers)."; return;
        }
        harnessDraft.provider_limits = { ...harnessDraft.provider_limits, [id]: snapshot.running_provider_limits?.[id] || 1 };
        harnessDirty = true; renderHarnessDraft(); enable();
      }));
      limits.append(addRow);
      harnessControls.append(limits);
      const background = control(harnessControls, "Background worker slots", "number", harnessDraft.background_slots ?? "",
        "2–63 sets an exact count on the worker's provider. Blank or 1 uses the default provider limit; set a provider limit above to go lower. Chat retains its interactive slot.",
        value => { harnessDraft.background_slots = value === "" ? null : Number(value); });
      background.min = "1"; background.max = "63"; background.step = "1";
      const taskTimeout = control(harnessControls, "Model call timeout (seconds)", "number",
        harnessDraft.model_timeout_seconds ?? "", "1–3600; upper limit per call for Coding, Review and managed LM Studio. CLI role limits can only shorten it. API pool routes use their own limit. Task and workflow deadlines may stop a call sooner. Blank uses the launch default: 120 seconds unless overridden.",
        value => { harnessDraft.model_timeout_seconds = value === "" ? null : Number(value); });
      taskTimeout.min = "1"; taskTimeout.max = "3600"; taskTimeout.step = "1";
      taskTimeout.addEventListener("input", updateTimeoutPreviews);
      control(harnessControls, "Implementation source index", "select", harnessDraft.self_index ?? "auto",
        "Auto refreshes installed source in the background. On demand waits for an explicit index refresh.",
        value => { harnessDraft.self_index = value; }, [["auto", "Auto"], ["on_demand", "On demand"]]);
      const history = harnessDraft.chat_history_budget ?? "auto";
      control(harnessControls, "Chat history budget", "select", typeof history === "number" ? "custom" : history,
        "Auto keeps more history when the model has room for it. Economy uses the smaller existing budget and expands for large recent messages. Custom limits history to your token count. A larger history costs more per message on a paid connection. Applies to the next new turn.",
        value => {
          harnessDraft.chat_history_budget = value === "custom" ? 32768 : value;
          renderHarnessDraft();
        }, [["auto", "Auto"], ["economy", "Economy"], ["custom", "Custom tokens"]]);
      if (typeof history === "number") {
        const tokens = control(harnessControls, "Chat history tokens", "number", history,
          "Enter at least 2,048 tokens. Required turn input may raise this budget. The route's available room can lower this limit.",
          value => { harnessDraft.chat_history_budget = Number(value); });
        tokens.min = "2048"; tokens.max = String(Number.MAX_SAFE_INTEGER); tokens.step = "1";
      }
      control(harnessControls, "Earlier tool results", "select", harnessDraft.chat_earlier_tool_results ?? "references",
        "References show what each tool did and how to read its saved result. Off keeps only the conversation. Applies to the next new turn.",
        value => { harnessDraft.chat_earlier_tool_results = value; },
        [["references", "References"], ["off", "Off"]]);
      const chatBudget = harnessDraft.chat_max_output_tokens;
      const commonBudgets = [2048, 4096, 8192];
      const customBudget = chatBudget != null && (customChatBudget || !commonBudgets.includes(chatBudget));
      control(harnessControls, "Chat output limit", "select", customBudget ? "custom" : String(chatBudget ?? ""),
        "Reasoning and reply tokens per lead-model call. Higher limits need free context and more time. Worker task budgets are separate. Launch settings override saved choices; automatic uses up to 4,096 and reduces the allowance to fit required instructions and current input. No restart needed: the next reply uses it; a reply already started keeps its limit.",
        value => {
          customChatBudget = value === "custom";
          harnessDraft.chat_max_output_tokens = customChatBudget ? (chatBudget ?? 4096) : value === "" ? null : Number(value);
          renderHarnessDraft();
        }, [["", "Use launch settings"], ["2048", "2,048 tokens"], ["4096", "4,096 tokens"], ["8192", "8,192 tokens"], ["custom", "Custom"]]);
      if (customBudget) {
        const budget = control(harnessControls, "Custom chat tokens", "number", chatBudget,
          "1-32,768 tokens. This is a ceiling, not reserved GPU memory or a guarantee the request will fit. No restart needed: the next reply uses it; a reply already started keeps its limit.",
          value => { harnessDraft.chat_max_output_tokens = value === "" ? null : Number(value); });
        budget.min = "1"; budget.max = "32768"; budget.step = "1";
      }
      const temperature = control(harnessControls, "API model temperature", "number",
        harnessDraft.model_temperature ?? "", "0–2; lower values favor consistency. Applies to native API chat and worker requests, not CLI models. Leave blank for the launch default (0.2). Providers may restrict sampling; final verification keeps temperature 0.",
        value => { harnessDraft.model_temperature = value === "" ? null : Number(value); });
      temperature.min = "0"; temperature.max = "2"; temperature.step = "0.05";
      // Source333a: one backup order for chats, workflow steps and reviewers, read live (no restart needed).
      const presets = ["as_today", "strongest_first", "free_first", "no_spending"];
      const savedOrder = harnessDraft.backup_order ?? "";
      const ownOrder = savedOrder && !presets.includes(savedOrder) ? savedOrder : "";
      control(harnessControls, "Backup order", "select", ownOrder ? "custom" : (savedOrder === "as_today" ? "" : savedOrder),
        "Which connected models take over when one fails, for chats, workflow steps and reviewers alike. A paid entry is your consent to paid backups; a chosen order also decides for reviewers. Local is last for now. A free or trial model still gets a backup, never a retry. Applies to the next backup after you save; no restart needed.",
        value => {
          if (value === "") delete harnessDraft.backup_order;
          else if (value !== "custom") harnessDraft.backup_order = value;
          else if (!harnessDraft.backup_order || presets.includes(harnessDraft.backup_order)) harnessDraft.backup_order = "cli, free, local";
          customOrder.value = value === "custom" ? harnessDraft.backup_order : "";
        }, [["", "As today: other CLI logins, free, unlabelled, paid only after a paid model, then local"],
            ["strongest_first", "Strongest first, free last: CLI logins, wait up to 10 min for a CLI, paid, unlabelled, free, local"],
            ["free_first", "Free first: CLI logins, free, unlabelled, paid, local"],
            ["no_spending", "No spending: CLI logins, wait up to 10 min for a CLI, free, local"],
            ["custom", "My own order (below)"]]);
      const customOrder = control(harnessControls, "My own backup order", "text", ownOrder,
        "Entries in order, separated by commas: cli, paid, unlabelled, free, local, a route's ref (for example endpoint:deepseek), and at most one wait_cli:N (wait up to N minutes, 1–60, for a CLI login due back). A model the order leaves out is never a backup.",
        value => { if (value.trim()) harnessDraft.backup_order = value.trim(); else delete harnessDraft.backup_order; });
      customOrder.maxLength = 2048; customOrder.placeholder = "cli, wait_cli:10, free, local";
      const held = control(harnessControls, "Logins kept out of backups", "text",
        (harnessDraft.backup_held_providers ?? []).join(" "),
        "Provider IDs separated by spaces, for example openai.codex-cli. Empty keeps none out: every connected login can back up a chat or a workflow. Keeping a login out applies now; letting one back in applies on restart.",
        value => {
          const ids = [...new Set(value.split(/\s+/).filter(Boolean))].sort();
          if (ids.length) harnessDraft.backup_held_providers = ids; else delete harnessDraft.backup_held_providers;
        });
      held.maxLength = 4096; held.placeholder = "none";
      control(harnessControls, "Spread new agents across CLI logins", "select", harnessDraft.spread_cli_work === false ? "off" : "",
        "On, the default: a new worker or reviewer that wasn't given a model takes the connected CLI login (Codex, Grok, Claude, Antigravity) least recently given to an agent, so one login's limit isn't spent first. A busy or cooling login is passed over, and a reviewer avoids its worker's login. Off: every such agent uses your default model. No restart needed.",
        value => {
          if (value === "off") harnessDraft.spread_cli_work = false; else delete harnessDraft.spread_cli_work;
        }, [["", "On: share the work between the logins"], ["off", "Off: use my default model"]]);
      const saveLast = control(harnessControls, "Logins saved for last", "text",
        (harnessDraft.cli_save_for_last ?? []).join(" "),
        "Provider IDs separated by spaces, for example openai.codex-cli. New agents get these only when the other logins are busy or cooling. Empty: all logins take turns. Applies to the next new agent after you save; no restart needed.",
        value => {
          const ids = [...new Set(value.split(/\s+/).filter(Boolean))].sort();
          if (ids.length) harnessDraft.cli_save_for_last = ids; else delete harnessDraft.cli_save_for_last;
        });
      saveLast.maxLength = 4096; saveLast.placeholder = "none";
      // Source332a review F11 and the route waits as settings (blank keeps the default; no restart needed).
      // B1 (2026-11-16): one choice; an old saved on/off keeps its meaning (on: the first, off: the last).
      const nearLimit = harnessDraft.cli_avoid_near_limit === false ? "ignore"
        : ["saved_last", "ar_decides", "ignore"].includes(harnessDraft.cli_avoid_near_limit) ? harnessDraft.cli_avoid_near_limit : "";
      control(harnessControls, "When a login is near its limit", "select", nearLimit,
        "Which CLI login a new worker or reviewer gets when one is near its usage limit. A login near its limit still takes work when nothing else is free. Let AR decide: AR compares how much of the limit is used with how much of its time has passed; a login on pace to last until its reset keeps its turn, one on pace to run out first goes last. Applies to the next new agent after you save; no restart needed.",
        value => {
          if (value === "") delete harnessDraft.cli_avoid_near_limit; else harnessDraft.cli_avoid_near_limit = value;
        }, [["", "Use it after all other free logins (default)"], ["saved_last", "Use it before the logins saved for last"],
            ["ar_decides", "Let AR decide by how fast it is used"], ["ignore", "No difference"]]);
      for (const [field, label, low, high, blank, hint] of [
        ["balance_recheck_seconds", "Balance read again after (seconds)", 60, 86400, 600, "How old a saved balance may be before a paid call reads it again."],
        ["rate_wait_first_seconds", "First wait after a rate limit (seconds)", 1, 3600, 30, "Used when the provider names no reset; it doubles on each repeat."],
        ["rate_wait_cap_seconds", "Longest wait after rate limits (seconds)", 30, 86400, 3600, "The doubling stops here."],
        ["out_wait_first_seconds", "First wait for a login that ran out (seconds)", 60, 86400, 3600, "Used when the provider names no reset; it doubles on each repeat."],
        ["out_wait_cap_seconds", "Longest wait for a login that ran out (seconds)", 600, 604800, 86400, "The doubling stops here."],
        ["reset_cap_days", "Longest provider reset used (days)", 1, 31, 7, "A reset the provider names further away is cut to this."],
        // Source337a: when a step leaves a route that keeps failing or making it wait.
        ["unreliable_lost_percent", "Leave a route that loses more time than it works (percent)", 0, 10000, 100, "After two failed calls, a step leaves its route once the time lost there (failed calls and waiting in line) passes this share of the time its calls worked; the route is held, its wait doubling on each repeat. 0: never."],
      ]) {
        const input = control(harnessControls, label, "number", harnessDraft[field] ?? "", `${low}–${high}. ${hint} Blank: ${blank}. No restart needed.`,
          value => { if (value === "") delete harnessDraft[field]; else harnessDraft[field] = Number(value); });
        input.min = String(low); input.max = String(high); input.step = "1"; input.placeholder = String(blank);
      }
      control(harnessControls, "Model routing updates", "select", harnessDraft.manual_routing_updates ? "manual" : "",
        "After an update, an idle agent moves to the new model routing by itself. Manual keeps every agent on its old routing until you press Update model routing. No restart needed.",
        value => {
          if (value === "manual") harnessDraft.manual_routing_updates = true; else delete harnessDraft.manual_routing_updates;
        }, [["", "Automatic for idle agents"], ["manual", "Only when I press Update model routing"]]);
      const recentDays = control(harnessControls, "Agents moved in the background (days)", "number",
        harnessDraft.routing_update_recent_days ?? "",
        "0–365. After an update, agents used within this many days move to the new routing in the background, one at a time, waiting while a chat, workflow or media job runs. Older agents move on their next chat. 0: none in the background. Blank: 7. Applies on restart.",
        value => {
          if (value === "") delete harnessDraft.routing_update_recent_days;
          else harnessDraft.routing_update_recent_days = Number(value);
        });
      recentDays.min = "0"; recentDays.max = "365"; recentDays.step = "1"; recentDays.placeholder = "7";
      const networkWait = control(harnessControls, "Wait for the network before switching models (seconds)", "number",
        harnessDraft.network_wait_seconds ?? "",
        "0–900. When this computer loses its internet connection, model calls wait this long for it to come back and then go again on the same model, instead of switching to backup models that can't connect either. A call waits only if nothing had arrived from the model yet. 0: switch at once. Blank: 180. No restart needed.",
        value => {
          if (value === "") delete harnessDraft.network_wait_seconds;
          else harnessDraft.network_wait_seconds = Number(value);
        });
      networkWait.min = "0"; networkWait.max = "900"; networkWait.step = "1"; networkWait.placeholder = "180";
      const discovery = control(harnessControls, "Account tool discovery wait (seconds)", "number",
        harnessDraft.cli_tool_discovery_seconds ?? "", "Time to load the tool list after the account software starts. Blank uses 20 seconds.",
        value => {
          if (value === "") delete harnessDraft.cli_tool_discovery_seconds;
          else harnessDraft.cli_tool_discovery_seconds = Number(value);
        });
      discovery.min = "1"; discovery.max = "300"; discovery.step = "1"; discovery.placeholder = "20";
      const startup = snapshot.harness.account_tool_startup;
      const atLaunch = startup?.cli_prewarm_set_at_launch === true;
      const enabled = atLaunch ? startup.cli_prewarm : harnessDraft.cli_prewarm !== false;
      const warm = control(harnessControls, "Warm account tools after startup", "select", enabled ? "on" : "off",
        "While AR is idle, load installed account software and check its version. A chat takes priority.",
        value => { harnessDraft.cli_prewarm = value === "on"; },
        atLaunch ? [[enabled ? "on" : "off", enabled ? "On (set at launch)" : "Off (set at launch)"]] : [["on", "On"], ["off", "Off"]]);
      if (atLaunch) warm.dataset.setAtLaunch = "true";
      // Source340a: AR's own logs and their search index.
      const historyDays = control(harnessControls, "Days of log history", "number",
        harnessDraft.log_history_days ?? "",
        "1–365. AR keeps its own logs, and the index Rocko searches them with, for this many days; older log files are removed. Blank: 7. No restart needed.",
        value => {
          if (value === "") delete harnessDraft.log_history_days;
          else harnessDraft.log_history_days = Number(value);
        });
      historyDays.min = "1"; historyDays.max = "365"; historyDays.step = "1"; historyDays.placeholder = "7";
      // A1 (2026-11-16): AR clears the project copies of conversations no one has used for this many days.
      const copyDays = control(harnessControls, "Days before an unused project copy is cleared", "number",
        harnessDraft.project_copy_days ?? "",
        "0–365. A conversation's project copy is cleared when nothing in the conversation has been used for this many days (and at least a day) and nothing in it is running or waiting; changes not written back are kept as a patch first. The conversation stays in your list. 0: never. Blank: 7.",
        value => {
          if (value === "") delete harnessDraft.project_copy_days;
          else harnessDraft.project_copy_days = Number(value);
        });
      copyDays.min = "0"; copyDays.max = "365"; copyDays.step = "1"; copyDays.placeholder = "7";
      // approve1 (B): an approval card nobody answers is declined after this many minutes; the turn goes on, told so.
      const answerMinutes = control(harnessControls, "Minutes an approval card waits for an answer", "number",
        harnessDraft.chat_approval_answer_minutes ?? "",
        "1–1440. When nobody answers an approval card in a chat for this long, AR declines it: the call does not run and the turn goes on, told why, even with no page open. Never longer than the turn's own time. Blank: 15. Rocko can change it too when you ask it to. Applies from the next check.",
        value => {
          if (value === "") delete harnessDraft.chat_approval_answer_minutes;
          else harnessDraft.chat_approval_answer_minutes = Number(value);
        });
      answerMinutes.min = "1"; answerMinutes.max = "1440"; answerMinutes.step = "1"; answerMinutes.placeholder = "15";
      const logCap = control(harnessControls, "Disk for logs (MB)", "number",
        harnessDraft.log_disk_cap_mb ?? "",
        "256–1048576. The most disk AR's logs and their search index may take together: half for the main log, a tenth for the log of page reads, the rest for the search index. When they reach it, the oldest go first, even inside the days above. Blank: 2048. No restart needed.",
        value => {
          if (value === "") delete harnessDraft.log_disk_cap_mb;
          else harnessDraft.log_disk_cap_mb = Number(value);
        });
      logCap.min = "256"; logCap.max = "1048576"; logCap.step = "1"; logCap.placeholder = "2048";
      // Source350: older copies of an engine after a newer one is selected.
      const oldEngines = control(harnessControls, "Older engine copies kept", "number",
        harnessDraft.old_engine_copies ?? "",
        "0–16. When a newer copy of an engine is selected, AR removes the older copies it replaced, once they are idle. This keeps the newest few of them for each engine. The selected copy and any engine you have not switched are never touched. Blank: 0. Raising it applies at once; lowering it applies from the next start. Cleanup runs after an engine update and once after each start.",
        value => {
          if (value === "") delete harnessDraft.old_engine_copies;
          else harnessDraft.old_engine_copies = Number(value);
        });
      oldEngines.min = "0"; oldEngines.max = "16"; oldEngines.step = "1"; oldEngines.placeholder = "0";
      // poll1: Sampled is the default (the empty choice); a saved "sampled" shows as it.
      control(harnessControls, "Rows of this page's timed reads", "select",
        harnessDraft.page_poll_rows === "sampled" ? "" : harnessDraft.page_poll_rows || "",
        "This page reads AR's state on timers (every few seconds). Sampled, the default: one row per kind of read a minute, with how many were left out, in a log of their own beside the main log. Own log: every one of those rows, in that log. Off: not written. A read that fails always stays in the main log, and nothing you click is a timed read. No restart needed.",
        value => {
          if (value) harnessDraft.page_poll_rows = value; else delete harnessDraft.page_poll_rows;
        }, [["", "Sampled"], ["own_log", "Own log"], ["off", "Off"]]);
      // Source341a: the log detail level.
      control(harnessControls, "Log detail", "select", harnessDraft.log_detail === "normal" ? "normal" : "",
        "Full, the default: AR's log also gets a row for each tool a CLI job or a model uses and for each model turn (the tool's name, how it ended, how long it took, token counts; never what was sent, read or written), so a task can be followed from the log alone. Normal: those rows are not written. No restart needed.",
        value => {
          if (value) harnessDraft.log_detail = value; else delete harnessDraft.log_detail;
        }, [["", "Full"], ["normal", "Normal"]]);
      // thinkfit1: a local model's thinking on its tool turns, where its load honours the level.
      control(harnessControls, "Local worker thinking", "select",
        ["low", "model_default"].includes(harnessDraft.local_worker_thinking) ? harnessDraft.local_worker_thinking : "",
        "Off, the default: on a local model's tool turns AR asks it not to think, so its reply goes on the work. Low: a little thinking. Model default: AR sends no thinking switch. AR checks each local model once after it loads and uses only a switch that model honours; where none works, this changes nothing.",
        value => {
          if (value) harnessDraft.local_worker_thinking = value; else delete harnessDraft.local_worker_thinking;
        }, [["", "Off"], ["low", "Low"], ["model_default", "Model default"]]);
      // Baby step 8 (W2): where an install finds a large file AR built that is not in the app image.
      const payloadFolder = control(harnessControls, "AR payload folder", "text", harnessDraft.payload_folder ?? "",
        "Where AR finds large files it built that are not in the app image: runtime packages, Python wheels and pack assets, in the folders named native-artifacts, python-wheels and component-pack-assets. A full Windows folder path; blank means this installation's config\\product folder. Every file is checked by size and fingerprint before use. Rocko changes this only with your own approval on its card, never under Full auto. Applies on restart.",
        value => {
          if (value.trim() === "") delete harnessDraft.payload_folder; else harnessDraft.payload_folder = value.trim();
        });
      payloadFolder.maxLength = 260; payloadFolder.placeholder = "E:\\AR-payload";
      const payloadAddress = control(harnessControls, "AR payload address", "text", harnessDraft.payload_address ?? "",
        "Where AR may download one of those files when it is not on this computer: an https address (http only on this computer). AR adds the folder and file name after it and checks the file's size and fingerprint before using it. Blank: no download. Rocko changes this only with your own approval on its card, never under Full auto. Applies on restart.",
        value => {
          if (value.trim() === "") delete harnessDraft.payload_address; else harnessDraft.payload_address = value.trim();
        });
      payloadAddress.maxLength = 2048; payloadAddress.placeholder = "https://";
      control(harnessControls, "Paid routes may back up reviewers", "select", harnessDraft.paid_reviewer_backups === false ? "off" : "",
        "On, the default: when a reviewer fails, paid routes come right after the CLI logins, so a review keeps its quality. This can cost a little on a paid route. Off: another CLI login or a free route first, and a paid route only when the reviewer's own route was paid. Workers are unchanged. Off applies now; On (it can spend) applies on restart. Only with the backup order As today; a chosen backup order decides for reviewers too.",
        value => {
          if (value === "off") harnessDraft.paid_reviewer_backups = false; else delete harnessDraft.paid_reviewer_backups;
        }, [["", "On: paid routes first after the CLI logins"], ["off", "Off: free routes first"]]);
      const toolsets = [["both", "Both toolsets"], ["ar", "AR tools only"], ["own", "Agent tools only"], ["none", "No tools"]];
      for (const [key, label] of [["all", "All account agents"], ["codex", "Codex"], ["claude-sdk", "Claude"], ["grok", "Grok"], ["antigravity", "Antigravity"]]) {
        const choices = key === "antigravity" ? toolsets.filter(([value]) => value !== "ar") : toolsets;
        control(harnessControls, label + " tools", "select", harnessDraft.cli_tools?.[key] ?? "",
          key === "antigravity"
            ? "Antigravity always runs its own CLI harness; AR tools attach over MCP when Both toolsets is selected."
            : "Applies to chat and jobs. Each role keeps its own permissions. An agent choice overrides the shared choice.",
          value => {
            harnessDraft.cli_tools = { ...harnessDraft.cli_tools };
            if (value) harnessDraft.cli_tools[key] = value; else delete harnessDraft.cli_tools[key];
          }, [["", key === "all" ? "Automatic (both, or saved legacy choice)" : "Follow shared or saved choice"], ...choices]);
      }
      control(harnessControls, "A worker's image tool starts ComfyUI when none is running", "select", harnessDraft.worker_image_starts_comfy === false ? "off" : "",
        "On, the default: when a worker's image tool finds no ComfyUI running, AR starts one on the GPU with the most room (Full auto checks the start as it checks the image), and stops it when that task ends. Off: the tool says ComfyUI is not running and the worker finishes without the image. Applies from the next image call.",
        value => {
          if (value === "off") harnessDraft.worker_image_starts_comfy = false; else delete harnessDraft.worker_image_starts_comfy;
        }, [["", "On"], ["off", "Off: the worker finishes without the image"]]);
      // sbfix1 (3): read when a Full auto request starts, so it applies to requests started after a change.
      const candidateCount = control(harnessControls, "Self-build candidates per request", "number",
        harnessDraft.self_build_candidate_limit ?? "",
        "1–8. How many self-build candidates one Full auto request may seal; each review round that asks for changes seals a new one. When they are used up the build stops and says so. Blank: 3. Rocko can change it too when you ask it to. Applies to requests started after a change.",
        value => {
          if (value === "") delete harnessDraft.self_build_candidate_limit;
          else harnessDraft.self_build_candidate_limit = Number(value);
        });
      candidateCount.min = "1"; candidateCount.max = "8"; candidateCount.step = "1"; candidateCount.placeholder = "3";
      control(harnessControls, "Self-builds that change safety checks", "select", harnessDraft.safety_self_install === true ? "auto" : "",
        "Wait for me, the default: when Rocko builds a change to its own safety checks (the self-build checks, reviews, tests, containment or updater), it stops before installing and tells you the candidate to apply in Self-build. Install: Full auto installs these too. The update gate and this setting wait for you unless Full auto never asks is on. Applies on restart.",
        value => {
          if (value === "auto") harnessDraft.safety_self_install = true; else delete harnessDraft.safety_self_install;
        }, [["", "Wait for me"], ["auto", "Install them in Full auto"]]);
      control(harnessControls, "Reuse a CLI's cache between calls", "select", harnessDraft.cli_cache_sessions === false ? "off" : "",
        "On, the default: the provider can reuse its cache for the part of a prompt an earlier call already sent, so calls answer sooner and cost less. Grok uses a fresh conversation ID for every call. Claude: Rocko's prompt goes in one block per message, so the cache can match the earlier blocks. Each call still sends Rocko's whole prompt. Off: every call is a new conversation, in one block. No restart needed.",
        value => {
          if (value === "off") harnessDraft.cli_cache_sessions = false; else delete harnessDraft.cli_cache_sessions;
        }, [["", "On"], ["off", "Off: a new conversation every call"]]);
      control(harnessControls, "Full auto may copy files in", "select", harnessDraft.full_auto_copy_in === false ? "off" : "",
        "On, the default: in Full auto, Rocko may copy files from an existing folder (your repo or its own code) into a private work copy without asking. Copying in only reads; your folder is not changed. Writing changes back into the real folder still asks. Off: each copy-in asks you. Applies on restart.",
        value => {
          if (value === "off") harnessDraft.full_auto_copy_in = false; else delete harnessDraft.full_auto_copy_in;
        }, [["", "On: copy in without asking"], ["off", "Off: ask before each copy-in"]]);
      // Source309a (auditor item 1 part A): read live by each start_change, so it applies without a restart.
      control(harnessControls, "Rocko may start follow-up work by itself", "select", harnessDraft.full_auto_follow_ups === false ? "off" : "",
        "On, the default: when a workflow's result comes back, Rocko may start the next piece of work on its own, within the request's limits. It must say why, and the chat shows \"Follow-up: <reason>\". Off: Rocko tells you what it would start next, and you decide. Rocko can change it too when you ask, as any setting. Applies right away; no restart needed.",
        value => {
          if (value === "off") harnessDraft.full_auto_follow_ups = false; else delete harnessDraft.full_auto_follow_ups;
        }, [["", "On: start follow-ups by itself"], ["off", "Off: tell me and wait"]]);
      // Wave 7 (Chris): explicit opt-in Unrestricted Browser Mode — strictly OFF unless user turns it on.
      control(harnessControls, "Unrestricted browser mode", "select", harnessDraft.unrestricted_browser === true ? "on" : "",
        "Off, the default: browser sessions follow standard public/preview rules. On: allows Rocko to open unrestricted Playwright sessions across public web, localhost, LAN, and local dashboards with full interaction (clicks, forms, POSTs, downloads, and screenshots) in Full auto and Standing autonomy. Only you can change this setting. Applies immediately; turning it off closes active unrestricted sessions.",
        value => {
          if (value === "on") harnessDraft.unrestricted_browser = true; else delete harnessDraft.unrestricted_browser;
        }, [["", "Off: standard browser limits (default)"], ["on", "On: unrestricted browsing & screenshots"]]);
      // Source311a (road line 1): only the default. A request's own brief and your steering lead; read live.
      control(harnessControls, "How open Rocko is to reviewers' ideas", "select", harnessDraft.idea_stance || "",
        "Used only when you haven't said otherwise for a request. Open: take good ideas readily and keep building toward the full thing. Balanced, the default: take ideas that clearly improve what you asked for and leave the rest as next steps. Strict: only what you asked for; ideas go on the list of next steps. You can also tell Rocko in any chat, in your own words, to be more open or tighter, or to wrap it up. Applies right away; no restart.",
        value => {
          if (value) harnessDraft.idea_stance = value; else delete harnessDraft.idea_stance;
        }, [["", "Balanced"], ["open", "Open"], ["strict", "Strict"]]);
      // perm-levels (the owner, 2026-11-24): the level for orchestrators without their own, and the confirm switch.
      control(harnessControls, "Permission level for new orchestrators", "select", harnessDraft.orchestrator_level_default ?? "",
        "The level an orchestrator starts at until you or Rocko choose one in its chat. Not set, the default: each message's mode decides, as before. Read only: it reads and answers; nothing that changes something runs. Ask before actions: every action asks. Ask only for risky actions: Full auto's actions run, and every stop below asks. Full auto: as set below. Applies from the next action; no restart.",
        value => {
          if (value) harnessDraft.orchestrator_level_default = value; else delete harnessDraft.orchestrator_level_default;
        }, [["", "Not set (each message decides)"], ["read_only", "Read only"], ["ask", "Ask before actions"], ["ask_risky", "Ask only for risky actions"], ["full_auto", "Full auto"]]);
      control(harnessControls, "Ask me before an agent raises a permission level", "select", harnessDraft.ask_before_raising_level === true ? "on" : "",
        "When you ask Rocko or another orchestrator to raise a level, let a Full auto stop run without asking, or turn on Full auto never asks, Off saves the change at once. On shows you a card first. Tightening these settings never asks. Only you can turn this confirmation off here.",
        value => {
          if (value === "on") harnessDraft.ask_before_raising_level = true; else delete harnessDraft.ask_before_raising_level;
        }, [["", "Off: change at once"], ["on", "On: show me a card for raises"]]);
      // Source218 (the user, 2026-11-05): each stop asks by default; the person may let Full auto run it.
      for (const [stop, label, hint] of [
        ["write_back", "Full auto writing back into your folders", "Ask me, the default: when a project finishes, Rocko shows you the write-back (a new git branch in your folder, your files and current branch untouched) and waits for your OK, and the same for undoing it. Run without asking: Full auto writes the branch and can undo it on its own. A folder without git still gets only the patch file. Applies on restart."],
        ["folder_access", "Full auto adding folders to copy from", "Ask me, the default: when a task needs a folder that isn't in Folders Rocko may copy from, you approve adding it. Run without asking: Full auto adds it on its own. A whole drive, a user profile, AppData and credential folders are always refused. Applies on restart."],
        ["research", "Full auto public web research", "Ask me, the default: research runs only when you tick it under Message options. Run without asking: every Full auto message may search and read public pages, within its action limit. Applies on restart."],
        ["runtime_stops", "Full auto stopping runtimes", "Ask me, the default: stopping or unloading a shared runtime (ComfyUI, speech, Omni, a model route) asks you, since it also stops other work using it. Run without asking: Full auto stops and unloads them on its own. Applies on restart."],
        ["workspace_edits", "Full auto editing your repo copies", "Ask me, the default: a worker edits a copy of one of your repositories only with the file and test permission you give for that message under Code changes and testing. Run without asking: in Full auto, workers may edit any file in that copy (not .git) and run tests offline in the sandbox, within the message's action limit. Your real folder is not changed; writing back is the separate switch above. Applies on restart."],
      ]) control(harnessControls, label, "select", (harnessDraft.full_auto_skip_stops ?? []).includes(stop) ? "run" : "", hint,
        value => {
          const chosen = new Set(harnessDraft.full_auto_skip_stops ?? []);
          if (value === "run") chosen.add(stop); else chosen.delete(stop);
          if (chosen.size) harnessDraft.full_auto_skip_stops = [...chosen].sort(); else delete harnessDraft.full_auto_skip_stops;
        }, [["", "Ask me"], ["run", "Run without asking"]]);
      const neverAsks = control(harnessControls, "Full auto never asks", "text", harnessDraft.full_auto_never_asks ?? "",
        "Off, the default. Type UNLOCK in capitals to let Full auto run every stop without asking: downloads, installs, paid services, deletions, writing back into your folders, new folders, stopping runtimes, editing your repo copies, and self-builds that change Rocko's safety checks, its update gate and these settings. It takes effect after a restart, and a warning shows in chat while it's on. The action limit, Revoke, undo and rollback still work. Clear the field to turn it off.",
        value => {
          if (value.trim() === "UNLOCK") harnessDraft.full_auto_never_asks = "UNLOCK"; else delete harnessDraft.full_auto_never_asks;
        });
      neverAsks.maxLength = 16; neverAsks.placeholder = "off";
      const running = snapshot.full_auto_stops;
      if (running?.never_asks === true || running?.runs_without_asking?.length) {
        harnessControls.append(el("p", "conversation-error", running.never_asks === true
          ? "Running now: Full auto never asks. Every stop runs without asking until you clear the field above and restart."
          : `Running now: Full auto runs these without asking: ${running.runs_without_asking.join(", ")}.`));
      }
      control(harnessControls, "Small tasks may skip the reviewer", "select", harnessDraft.fast_path === false ? "off" : "",
        "On, the default: when Rocko plans a small change (one worker editing at most 4 files and 64 KB), it may leave out the separate reviewer. The change is accepted only when its test passes on the final files; a failed test goes back to the worker, and a change that grows past that size stops and is planned again with a reviewer. Off: every workflow needs a reviewer. Off applies now; On (it skips a reviewer) applies on restart.",
        value => {
          if (value === "off") harnessDraft.fast_path = false; else delete harnessDraft.fast_path;
        }, [["", "On: small changes are accepted on their test"], ["off", "Off: always a reviewer"]]);
      control(harnessControls, "Conversation quote memory", "select", harnessDraft.quote_memory_after_reply === false ? "before" : "",
        "After the reply, the default: when a long conversation is shortened to fit, Rocko answers first and then saves exact quotes of earlier decisions; they join the conversation from the next turn. Before the reply: Rocko saves the quotes first, so this turn already sees them, but the answer can wait up to 45 seconds. Either way the full history stays saved. Takes effect on the next turn.",
        value => {
          if (value === "before") harnessDraft.quote_memory_after_reply = false; else delete harnessDraft.quote_memory_after_reply;
        }, [["", "After the reply"], ["before", "Before the reply"]]);
      const folders = control(harnessControls, "Folders Rocko may copy from", "text",
        (harnessDraft.copy_from_folders ?? []).join("; "),
        "Full Windows folder paths separated by semicolons, for example E:\\work\\my-repo. Rocko may copy files from these into its own private copy; your folder is never changed, and secret-looking files, .git and dependency folders stay out. System, profile, app-data and credential folders are refused. Empty: Rocko copies only its own files. Takes effect at once.",
        value => {
          const list = [...new Set(value.split(";").map(item => item.trim()).filter(Boolean))];
          if (list.length) harnessDraft.copy_from_folders = list; else delete harnessDraft.copy_from_folders;
        });
      folders.maxLength = 4400; folders.placeholder = "none";
      const local = el("section", "models-runtime-stack");
      local.append(el("h3", "", "LM Studio"));
      control(local, "LM Studio management", "select", harnessDraft.lm_studio ? "saved" : "launch",
        "Save the SDK connection for loading and unloading models. Inference uses the server API.",
        value => {
          harnessDraft.lm_studio = value === "saved" ? {endpoint: "http://127.0.0.1:1234", windows_python: ""} : null;
          renderHarnessDraft();
        }, [["launch", "Use launch settings"], ["saved", "Saved server"]]);
      if (harnessDraft.lm_studio) {
        const connection = harnessDraft.lm_studio;
        control(local, "LM Studio server URL", "url", connection.endpoint,
          "Server address only, such as http://127.0.0.1:1234. Do not append /v1.",
          value => { connection.endpoint = value; }).maxLength = 2048;
        if (!linuxHost()) {
          const bridge = control(local, "Windows Python path", "text", connection.windows_python,
            "For LM Studio on Windows, enter the absolute WSL path to Python.exe, for example /mnt/c/Users/you/AppData/Local/Programs/Python/Python313/python.exe. Leave blank for a server reachable directly from Linux.",
            value => { connection.windows_python = value; });
          bridge.maxLength = 4096;
          bridge.placeholder = "/mnt/c/Users/you/…/python.exe";
        }
      }
      harnessControls.append(local);
      for (const role of ["worker", "reviewer"]) {
        const row = el("section", "creator-form-grid two");
        const label = role === "worker" ? "Coding" : "Review";
        const current = harnessDraft.cli[role];
        control(row, `${label} CLI`, "select", current?.transport ?? "",
          "Use launch settings to keep the current profile. Explicit launch profiles take precedence.",
          value => {
            if (value) {
              harnessDraft.cli[role] = { transport: value, model: "configured-default", reasoning_effort: "", context_tokens: 16384, capacity: 1 };
              if (role === "worker") { harnessDraft.primary_route_ref = null; delete harnessDraft.primary_local_setup; }
            }
            else delete harnessDraft.cli[role];
            renderHarnessDraft();
          }, [["", "Use launch settings"], ["codex_cli", "Codex CLI"], ["grok_cli", "Grok CLI"], ["claude_agent_sdk", "Claude Code (SDK)"], ["antigravity_cli", "Antigravity CLI"]]);
        if (current) {
          const modelInput = control(row, `${label} model`, "text", current.model, current.transport === "claude_agent_sdk"
            ? "Exact model ID or alias; configured-default uses Sonnet."
            : "Exact model ID, or configured-default to use the CLI's own setting.", value => { current.model = value; });
          modelInput.maxLength = 512;
          const catalog = snapshot.cli_model_catalogs?.[current.transport];
          if (catalog) {
            const models = cliModelRows(snapshot, current.transport);
            if (models.length) {
              control(row, `${label} available model`, "select", "", catalog.detail,
                value => {
                  if (value && models.some(model => model.model === value)) {
                    current.model = value;
                    // Choosing a model never guesses its context or changes an
                    // existing reasoning choice. Saving remains explicit.
                    renderHarnessDraft();
                  }
                }, [["", "Choose a model from the installed version"],
                    ...models.map(model => [model.model, `${model.display_name} (${model.model})`])]);
              const metadata = el("p", "governance-scope-note");
              const updateMetadata = () => {
                const selected = models.find(model => model.model === current.model);
                metadata.textContent = selected
                  ? `Advertised reasoning: ${selected.reasoning_efforts.join(", ") || "not reported"}. ` +
                    `CLI default: ${selected.default_reasoning_effort || "not reported"}. Context is not supplied by this catalog.`
                  : "No advertised metadata for this model; manual entry remains available.";
              };
              modelInput.addEventListener("input", updateMetadata);
              updateMetadata();
              row.append(metadata);
            } else row.append(el("p", "governance-scope-note", catalog.detail));
          }
          const selectedModel = cliModelRows(snapshot, current.transport).find(model => model.model === current.model);
          const levels = cliReasoningLevels(current.transport, selectedModel);
          if (current.reasoning_effort && !levels.includes(current.reasoning_effort)) levels.push(current.reasoning_effort);
          const levelNames = { minimal: "Minimal", low: "Low", medium: "Medium", high: "High", xhigh: "Extra high", max: "Maximum", ultra: "Ultra" };
          control(row, `${label} reasoning`, "select", current.reasoning_effort,
            "Higher reasoning can improve difficult work and take longer. Support depends on the selected model.",
            value => { current.reasoning_effort = value; }, [["", current.transport === "claude_agent_sdk" ? "Default (Medium)" : "CLI default"],
              ...levels.map(level => [level, levelNames[level] || level])]);
          if (current.transport === "codex_cli") {
            control(row, `${label} service tier`, "select", current.service_tier ?? "",
              "Fast requires model and account support and may use more quota. Default keeps provider defaults.",
              value => { if (value) current.service_tier = value; else delete current.service_tier; },
              [["", "Default"], ["fast", "Fast"]]);
          } else if (current.transport === "grok_cli") {
            const turns = control(row, `${label} CLI turns`, "number", current.max_turns ?? "",
              "Optional Grok internal turn limit, 1–200. Agent Rocko's task and tool limits still apply.",
              value => { if (value) current.max_turns = Number(value); else delete current.max_turns; });
            turns.min = "1"; turns.max = "200"; turns.step = "1";
          }
          const timeout = control(row, `${label} timeout (seconds)`, "number", current.timeout_seconds ?? "",
            "Optional shorter per-request limit, 1–3600 seconds. Cannot exceed Model call timeout (blank defaults to 120 seconds unless launch settings override it). Task and workflow deadlines also apply.",
            value => { if (value) current.timeout_seconds = Number(value); else delete current.timeout_seconds; });
          timeout.min = "1"; timeout.max = "3600"; timeout.step = "1";
          const timeoutNote = el("p", "governance-scope-note");
          timeoutPreviews.push({ role, label, note: timeoutNote });
          timeout.addEventListener("input", updateTimeoutPreviews);
          row.append(timeoutNote);
          for (const [key, name, low, high, hint] of [["context_tokens", "context tokens", 512, 2097152, "Match the model's usable context. Includes prompts, tools and answer."],
            ["capacity", "concurrent requests", 1, 64, "Provider and system resource limits also apply."]]) {
            const input = control(row, `${label} ${name}`, "number", current[key], hint, value => { current[key] = Number(value); });
            input.min = String(low); input.max = String(high); input.step = "1";
          }
        }
        harnessControls.append(row);
      }
      updateTimeoutPreviews();
      harnessControls.append(el("p", "creator-help", "Agent Rocko manages tools, web access, skills, sessions and teams. CLI requests run in an isolated read-only workspace; use Agent Rocko's conversation and task controls to resume work."));
    }
    async function writeHarness() {
      if (!active || busy || saveHarness.disabled) return;
      if (!harnessPending) {
        const settings = structuredClone(harnessDraft);
        if (linuxHost() && settings.lm_studio) settings.lm_studio.windows_python = "";
        harnessPending = { action: "endpoints.harness_save", settings,
          expected_revision: harnessRevision, command_id: makeIdentity("harness-settings") };
      }
      const current = ++epoch;
      busy = true; enable(); harnessFeedback.textContent = "Saving harness settings…";
      let confirmed = false;
      try {
        const result = await request(harnessPending, true);
        if (!active || current !== epoch) return;
        if (result?.schema_version !== 1 || result.saved?.revision !== harnessPending.expected_revision + 1) throw new Error("Harness settings receipt is invalid.");
        harnessPending = null; harnessDirty = false; confirmed = true;
        harnessFeedback.textContent = result.primary_apply_mode === "when_idle" ? waitingForPrimary : `Harness settings saved. ${harnessRestartWords(result.restart_fields, true, result.not_applied)}`;
      } catch (error) {
        if (!active || current !== epoch) return;
        if ([
          "models.endpoints.invalid_request",
          "models.endpoints.chat_window",
          "models.endpoints.conflict",
          "models.endpoints.cancelled",
          "models.endpoints.reviewer_not_independent",
          "models.endpoints.local_ui_required",
          "models.endpoints.live_message_required",
          "models.endpoints.unavailable"
        ].includes(error?.code)) {
          harnessPending = null;
          harnessFeedback.textContent = error.message || "Harness settings were not saved.";
        } else harnessFeedback.textContent = "The save result needs checking. Check harness save uses the same request to avoid duplicates.";
      } finally {
        if (current === epoch) { busy = false; enable(); if (confirmed) await readStatus(); }
      }
    }
    readStatus();
    readStartOptions();
    return {
      onProductState() {},
      suspend() { active = false; epoch += 1; startAsking = false; cancelGuardianWait(); busy = false; keyFields.secret.value = ""; for (const controller of controllers) controller.abort(); enable(); },
      resume() { if (!disposed) { active = true; readStatus(); readStartOptions(); } },
      dispose() { disposed = true; active = false; epoch += 1; startAsking = false; cancelGuardianWait(); keyFields.secret.value = ""; for (const controller of controllers) controller.abort(); }
    };
  };
}
