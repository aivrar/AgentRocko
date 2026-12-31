"use strict";

let fieldId = 0;
function el(tag, text = null, className = "") {
  const node = document.createElement(tag);
  if (text !== null) node.textContent = text;
  if (className) node.className = className;
  return node;
}
function button(label, run, disabled = false) {
  const node = el("button", label, "button secondary");
  node.type = "button"; node.disabled = disabled;
  node.addEventListener("click", run);
  return node;
}
function field(label, value, update, {type = "text", options = null, automatic = null, whole = false} = {}) {
  const wrapper = el("label", null, "creator-field");
  const input = el(options ? "select" : "input");
  input.className = "creator-input";
  input.id = `server-field-${++fieldId}`;
  if (options) for (const [key, title] of options) {
    const option = el("option", title); option.value = key; input.append(option);
  } else input.type = type;
  input.value = String(value ?? "");
  if (automatic !== null) input.placeholder = automatic;
  // A blank number is unset. Only an explicit zero can request a permanent token.
  const read = () => type !== "number" ? input.value
    : input.value.trim() === "" || (whole && !/^\d+$/.test(input.value)) ? null : Number(input.value);
  input.addEventListener(options ? "change" : "input", () => update(read()));
  wrapper.append(el("span", label, "creator-field-label"), input);
  return wrapper;
}
function download(name, text, type = "application/x-pem-file") {
  const url = URL.createObjectURL(new Blob([text], {type}));
  const anchor = el("a"); anchor.href = url; anchor.download = name; anchor.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
// One status-line clause without its trailing period or spaces; empty when the note is missing.
const clause = text => (text == null ? "" : String(text).trim().replace(/[.\s]+$/, ""));

export function createServerAccessPanel({client, mode = "server"}) {
  const root = el("section", null, "panel creator-workspace-stack");
  root.dataset.serverAccess = mode;
  let data = null, error = null, busy = false, operation = "", clients = [], token = null;
  let disposed = false, generation = 0;
  let network = null, routes = null, listVersion;
  let credentialId = "my-app", preset = "models", days = 30, rate = 120, concurrency = 8;
  let customScopes = new Set();
  const request = (path, body, options = {}) => client.invoke(path, {
    method: body === undefined ? "GET" : "POST", ...(body === undefined ? {} : {body}), ...options
  });
  async function load({replaceDraft = false} = {}) {
    data = await request("/server");
    if (network === null || replaceDraft) {
      network = {...data.config};
      network.listen_address ||= data.network_addresses?.[0] || "";
      if (!data.windows_forwarding_required) network.public_host ||= network.listen_address;
    }
    if (routes === null || replaceDraft) {
      routes = data.cli.routes.map(row => ({...row}));
      listVersion = data.cli.list_version;
    }
    if (mode === "clients") clients = (await request("/server/clients", {action: "list"}, {readOnly: true})).clients;
  }
  async function run(label, call, {replaceDraft = false} = {}) {
    if (busy || disposed) return;
    const current = generation;
    busy = true; operation = label; error = null; draw();
    try {
      await call();
      if (disposed || current !== generation) return;
      await load({replaceDraft});
    } catch (failure) {
      if (disposed || current !== generation) return;
      error = failure?.message || "Request failed. Refresh before repeating a change with an unknown outcome.";
    } finally {
      if (!disposed && current === generation) { busy = false; draw(); }
    }
  }
  function heading(title) {
    const panel = el("section", null, "panel creator-workspace-stack"); panel.append(el("h3", title)); return panel;
  }
  function status() {
    const panel = heading("Unified gateway");
    panel.append(el("p", `Local app: ${data.local_url}`));
    panel.append(el("p", data.public_url ? `Network API: ${data.public_url} (${data.state})` : "Network access is off. The local app remains available."));
    panel.append(el("p", `OpenAI chat base URL: ${data.openai_base_url}`));
    panel.append(el("p", "Models, CLI inference and creative jobs share this gateway. TTS, Omni, Comfy, editor jobs and outputs use the documented native /api/v1 routes. Private engine ports stay internal."));
    if (data.last_error) panel.append(el("p", data.last_error, "inline-error"));
    if (data.certificate_pem) panel.append(button("Download network trust certificate", () => download("agent-rocko-network-ca.pem", data.certificate_pem)));
    panel.append(button("Download standalone Python API client", () => run("Reading the standalone API client", async () => {
      const source = await request("/server/client");
      download(source.filename, source.content, "text/x-python");
    }), busy));
    panel.append(el("p", "On the other device, trust this certificate and use an Agent Rocko client token. Your hosted-provider keys and CLI logins stay in Rocko."));
    return panel;
  }
  function networkPanel() {
    const panel = heading("Network access");
    const enabled = field("Access", network.enabled ? "on" : "off", v => {network.enabled = v === "on";},
      {options: [["off", "Local only"], ["on", "HTTPS on my network"]]});
    const choices = [...new Set([network.listen_address, ...(data.network_addresses || [])])].filter(Boolean).map(v => [v, v]);
    if (!choices.length) choices.push(["", "No network interface detected"]);
    panel.append(enabled, field("Runtime network interface", network.listen_address, v => {
      const previous = network.listen_address; network.listen_address = v;
      if (!data.windows_forwarding_required && network.public_host === previous) network.public_host = v;
      draw();
    }, {options: choices}),
      field(data.windows_forwarding_required ? "This Windows computer's LAN IP" : "Address or DNS name other devices will use", network.public_host, v => {network.public_host = v;}));
    if (data.windows_forwarding_required) panel.append(button("Find Windows network IP", () => run("Reading Windows network addresses", async () => {
      const result = await request("/server/actions", {action: "windows.addresses", confirmed: true});
      if (!result.addresses.length) throw Error("No active Windows network with a default gateway was found.");
      network.public_host = result.addresses[0];
    }), busy));
    panel.append(el("p", `The public network port is ${data.port}. Enabling HTTPS keeps the local UI and guardian on loopback.`));
    panel.append(button("Apply network settings", () => run("Applying network settings", () => request("/server/actions", {
      action: "network.configure", config: {...network}, confirmed: true
    }), {replaceDraft: true}), busy));
    if (data.windows_forwarding_required) {
      panel.append(el("p", "After enabling HTTPS, allow Windows forwarding once. Windows asks for administrator confirmation. Forwarding and its private-network firewall rule are persistent; remove them here when no longer wanted."));
      if (data.windows_forwarding) panel.append(el("p", `Windows forwarding: ${data.windows_forwarding.state.replaceAll("_", " ")}`));
      panel.append(button("Allow this port through Windows", () => run("Waiting for Windows administrator confirmation and network setup", () =>
        request("/server/actions", {action: "windows.apply", confirmed: true}, {timeoutMs: 150000})), busy || data.state !== "ready"));
      panel.append(button("Remove Windows forwarding", () => run("Removing this app's Windows forwarding", () =>
        request("/server/actions", {action: "windows.remove", confirmed: true}, {timeoutMs: 150000})), busy || !data.certificate_pem));
    }
    return panel;
  }
  function cliPanel() {
    const panel = heading("CLI models available to other apps");
    panel.append(el("p", "Listed models use their account's sign-in and share its capacity. You can also add a model ID manually."));
    if (data.cli.configuration_error) panel.append(el("p", data.cli.configuration_error, "inline-error"));
    if (data.cli.automatic_note) panel.append(el("p", data.cli.automatic_note));
    if (listVersion && (listVersion !== data.cli.list_version || error?.includes("model list changed"))) {
      panel.append(button("Review updated model list", () => run("Reading current models", async () => {
        const current = await request("/server");
        routes = current.cli.routes.map(row => ({...row}));
        listVersion = current.cli.list_version;
      }), busy));
    }
    for (const [account, settings] of Object.entries(data.cli.accounts || {})) {
      const [provider, profile] = account.split("/");
      const name = {claude_agent_sdk: "Claude", codex_cli: "Codex", grok_cli: "Grok", antigravity_cli: "Antigravity"}[provider] || provider;
      const label = el("label", null, "creator-field");
      const toggle = el("input");
      toggle.type = "checkbox";
      toggle.checked = settings.automatic;
      label.append(el("span", name + (profile === "reviewer" ? " (reviewer)" : "") + " · " + settings.label), toggle);
      toggle.addEventListener("change", () => run("Updating automatic models", async () => {
        const updated = await request("/server/cli", {action: "configure", confirmed: true, account, automatic: toggle.checked, ...(listVersion ? {list_version: listVersion} : {})});
        // Keep edits to surviving rows and any unsaved additions or removals in this form.
        const previousIds = new Set(data.cli.routes.map(row => row.id));
        const currentIds = new Set(updated.routes.map(row => row.id));
        routes = routes.filter(row => !previousIds.has(row.id) || currentIds.has(row.id));
        const draftIds = new Set(routes.map(row => row.id));
        routes.push(...updated.routes.filter(row => !previousIds.has(row.id) && !draftIds.has(row.id)).map(row => ({...row})));
        data.cli = updated;
        listVersion = updated.list_version;
      }));
      panel.append(label);
      if (settings.note) panel.append(el("p", settings.note));
    }
    for (const row of routes) {
      const live = data.cli.status.find(item => item.route_ref === `model-route:cli/${row.id}`);
      const group = el("fieldset", null, "creator-workspace-stack");
      group.append(el("legend", row.id || "New CLI route"));
      group.append(field("Route ID", row.id, v => {row.id = v;}),
        field("CLI", row.transport, v => {row.transport = v;}, {options: [["codex_cli", "Codex"], ["grok_cli", "Grok"], ["claude_agent_sdk", "Claude"], ["antigravity_cli", "Antigravity"]]}),
        field("Login profile", row.profile, v => {row.profile = v;}, {options: [["worker", "Primary"], ["reviewer", "Review"]]}),
        field("Model ID or configured-default", row.model, v => {row.model = v;}));
      const details = el("details"); details.append(el("summary", "Context and capacity"));
      const reported = data.cli.reported_context?.[row.id];
      details.append(el("p", "Leave a number empty for automatic. The working context is what each call fills: 32768 tokens, today's size; a larger one costs more usage and time. The model's own reported limit is always respected."));
      details.append(field("Working context tokens", row.context_tokens, v => {row.context_tokens = v;},
          {type: "number", automatic: `Automatic (${live?.context_tokens ?? 32768}${reported ? `; model reports ${reported}` : ""})`}),
        field("Shared profile capacity", row.capacity, v => {row.capacity = v;}, {type: "number", automatic: `Automatic (${live?.automatic_capacity ?? "starts at 2, or 1 on a copied login"}; moves with use)`}),
        field("Call timeout in seconds", row.timeout_seconds, v => {row.timeout_seconds = v;}, {type: "number", automatic: "Automatic (180 for now)"}),
        field("Reasoning effort (blank uses CLI default)", row.reasoning_effort, v => {row.reasoning_effort = v;}));
      group.append(details, button("Remove this route", () => {routes = routes.filter(item => item !== row); draw();}, busy));
      panel.append(group);
    }
    panel.append(button("Add CLI model route", () => {
      let index = 1; while (routes.some(row => row.id === `cli-model-${index}`)) index += 1;
      routes.push({id: `cli-model-${index}`, transport: "codex_cli", profile: "worker", model: "configured-default",
        context_tokens: null, capacity: null, timeout_seconds: null, reasoning_effort: ""}); draw();
    }, busy || routes.length >= 64));
    panel.append(button("Save CLI routes", () => run("Saving explicit CLI model routes", () => request("/server/cli", {
      action: "configure", routes, confirmed: true, ...(listVersion ? {list_version: listVersion} : {})
    }), {replaceDraft: true}), busy));
    for (const item of data.cli.status) {
      // Each note may end with its own period; trim it so the joined line never reads ".." or ".;".
      const parts = [
        `${item.route_ref}: ${item.state}`,
        `${item.context_tokens} working context tokens`,
        `${item.available_capacity}/${item.capacity} shared profile slots (${item.automatic_capacity == null ? "saved number" : `automatic: ${item.automatic_capacity}`})`,
        `global provider limit ${item.global_resource_limit ?? "not composed"}`,
        clause(item.account_access) || "not checked yet",
        clause(item.last_call),
        clause(item.list_note),
        item.cli_tools ? "tools: " + item.cli_tools.mode + (item.cli_tools.reason ? " (" + item.cli_tools.reason + ")" : "") : "",
        clause(item.held_note),
        clause(item.account_note),
      ];
      panel.append(el("p", parts.filter(Boolean).join("; ") + "."));
    }
    for (const item of data.cli.status.filter(row => row.enabled === false && !row.retiring)) {
      panel.append(button("Enable " + (item.display_name || item.model), () => run("Enabling model", () =>
        request("/server/cli", {action: "configure", confirmed: true,
          route_id: item.route_ref.slice("model-route:cli/".length), enabled: true}), {replaceDraft: true}), busy));
    }
    for (const job of new Map(data.cli.status.flatMap(row => (row.waiting_jobs || []).map(job => [JSON.stringify(job), job]))).values())
      panel.append(el("p", job.owner + " · " + job.purpose + " · " + job.reason));
    panel.append(el("p", "All calls also need global CPU/RAM/provider admission. Provider-budget changes in Settings apply at restart; a larger route capacity cannot bypass that budget."));
    return panel;
  }
  function selectedScopes() {
    const available = data.available_scopes || [];
    const models = new Set(["models:invoke", "capabilities:read", "contracts:read", "system:read"]);
    const creatives = new Set(["tts:invoke", "tts:manage", "omni:invoke", "omni:manage", "comfy:invoke", "comfy:manage", "comfy:bridge",
      "vme:projects", "vme:timeline", "vme:render", "media:finish", "media:process", "artifacts:read", "operations:read", "operations:control",
      "artifacts:manage", "capabilities:read", "contracts:read", "system:read"]);
    return available.filter(v => preset === "all" || (preset === "custom" ? customScopes : preset === "creative" ? creatives : models).has(v));
  }
  function clientsPanel() {
    const panel = heading("Connect another app");
    panel.append(field("Client name / ID", credentialId, v => {credentialId = v;}),
      field("Access", preset, v => {preset = v; draw();}, {options: [["models", "Chat and models"], ["creative", "Creative tools and outputs"], ["all", "Full public API access"], ["custom", "Choose exact scopes"]]}),
      field("Expires after days (0 means no expiry)", days, v => {days = v;}, {type: "number", whole: true}));
    const limits = el("details"); limits.append(el("summary", "Client limits and scopes"));
    limits.append(field("Requests per minute", rate, v => {rate = v;}, {type: "number"}),
      field("Concurrent requests", concurrency, v => {concurrency = v;}, {type: "number"}));
    if (preset === "custom") for (const scope of data.available_scopes) {
      const label = el("label"); const input = el("input"); input.type = "checkbox"; input.checked = customScopes.has(scope);
      input.addEventListener("change", () => input.checked ? customScopes.add(scope) : customScopes.delete(scope));
      label.append(input, el("span", scope)); limits.append(label);
    } else limits.append(el("p", selectedScopes().join(", ")));
    panel.append(limits, button("Create client token", () => run("Creating a scoped client token", async () => {
      if (!Number.isInteger(days) || days < 0 || days > 366) {
        throw new Error("Enter a whole number of days from 0 to 366. Use 0 for no expiry.");
      }
      const result = await request("/server/clients", {action: "issue", credential_id: credentialId,
        scopes: selectedScopes(), expires_seconds: days * 86400, requests_per_minute: rate, max_concurrent: concurrency, confirmed: true});
      token = result.bearer_token;
    }), busy));
    if (token) {
      const secret = el("section", null, "panel"); secret.dataset.clientToken = "shown-once";
      const input = el("textarea", null, "creator-input"); input.readOnly = true; input.value = token; input.setAttribute("aria-label", "New Agent Rocko client token");
      secret.append(el("h4", "Save this token now"), el("p", "It is shown once and is not kept in browser storage or chat."), input,
        button("Copy client token", async () => {
          try { await navigator.clipboard.writeText(token); }
          catch { error = "Select and copy the token above; clipboard access is unavailable."; draw(); }
        }), button("Dismiss token", () => {token = null; draw();}));
      panel.append(secret);
    }
    for (const row of clients) {
      const item = el("section", null, "panel"); item.append(el("h4", row.credential_id),
        el("p", `${row.revoked_at_ns ? "Revoked" : "Issued"}: ${row.scopes.join(", ")}`));
      if (!row.revoked_at_ns) item.append(button("Revoke this client", () => run("Revoking client access", () => request("/server/clients", {
        action: "revoke", credential_id: row.credential_id, confirmed: true
      })), busy));
      panel.append(item);
    }
    return panel;
  }
  function draw() {
    if (disposed) return;
    root.replaceChildren(el("h2", mode === "clients" ? "Remote client access" : "Network and model access"));
    if (busy) {
      const progress = el("progress"); progress.setAttribute("aria-label", operation);
      root.append(progress, el("p", operation, "live-progress"));
    }
    if (error) root.append(el("p", error, "inline-error"));
    if (data) {
      root.append(status(), mode === "clients" ? clientsPanel() : networkPanel());
      if (mode !== "clients") root.append(cliPanel());
    } else if (!busy) root.append(el("p", "Server controls are unavailable in this composition. Refresh to inspect the service status."));
    root.append(button("Refresh server status", () => run("Reading actual server state", () => Promise.resolve()), busy));
    if (busy && typeof root.querySelectorAll === "function") {
      for (const input of root.querySelectorAll("input,select,textarea")) input.disabled = true;
    }
  }
  draw();
  run("Reading actual server state", () => Promise.resolve());
  return {
    element: root,
    dispose() {
      disposed = true;
      generation += 1;
      token = null;
    }
  };
}
