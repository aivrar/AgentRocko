"use strict";
import {errorState,loadingState} from "./ui-states.js";

import { createConnectorAccountsPanel } from "./connector-accounts.js";
import {createRuntimeUpdatePanel} from "./runtime-update-panel.js";
import {createRetentionPreviewPanel} from "./retention-preview-panel.js";
import {createStoragePanel} from "./storage-panel.js";
import {artifactSizeLabel} from "./ui-presentation.js";

const DEFAULT_SETTINGS_SCOPES = Object.freeze(["app:agent-rocko", "user:user"]);
const MAX_VISIBLE_CAPABILITIES = 48;
const MAX_VISIBLE_COMPONENTS = 64;
const MAX_VISIBLE_UPDATES = 64;

const INTELLIGENCE_TERMS = Object.freeze([
  "conversation", "harness", "history", "model", "orchestrator", "resource", "tool"
]);
const CREATION_TERMS = Object.freeze([
  "artifact", "canvas", "comfy", "media", "omni", "tts", "vme"
]);

function element(tagName, className = "", text = null) {
  const node = document.createElement(tagName);
  if (className) node.className = className;
  if (text !== null && text !== undefined) node.textContent = String(text);
  return node;
}

function button(label, className = "button") {
  const node = element("button", className, label);
  node.type = "button";
  return node;
}

function readable(value) {
  return String(value ?? "unknown")
    .replaceAll("_", " ")
    .replace(/\b\w/g, (letter) => letter.toUpperCase());
}

function boundedText(value, maximum = 512) {
  const text = String(value ?? "");
  return text.length > maximum ? `${text.slice(0, maximum)}\u2026` : text;
}

function keywordMatch(values, terms) {
  if (!terms.length) return true;
  const haystack = values.flat().filter((value) => value !== null && value !== undefined)
    .join(" ").toLocaleLowerCase();
  return terms.some((term) => haystack.includes(term));
}

export function selectSettingsCapabilities(catalog, terms = [], limit = MAX_VISIBLE_CAPABILITIES) {
  if (!Number.isSafeInteger(limit) || limit < 1 || limit > MAX_VISIBLE_CAPABILITIES) {
    throw new RangeError(`limit must be within [1, ${MAX_VISIBLE_CAPABILITIES}]`);
  }
  if (!Array.isArray(terms) || terms.some((term) => typeof term !== "string" || !term)) {
    throw new TypeError("terms must be non-empty strings");
  }
  const capabilities = Array.isArray(catalog?.capabilities) ? catalog.capabilities : [];
  const matched = capabilities.filter((capability) => keywordMatch([
    capability?.capability_id,
    capability?.summary,
    capability?.required_scopes,
    capability?.routes?.map((route) => route?.path)
  ], terms));
  return Object.freeze({
    items: Object.freeze(matched.slice(0, limit)),
    total: matched.length,
    omitted: Math.max(0, matched.length - limit)
  });
}

export function projectSettingsComponents(firstRun, componentState, terms = [], limit = MAX_VISIBLE_COMPONENTS) {
  if (!Number.isSafeInteger(limit) || limit < 1 || limit > MAX_VISIBLE_COMPONENTS) {
    throw new RangeError(`limit must be within [1, ${MAX_VISIBLE_COMPONENTS}]`);
  }
  if (!Array.isArray(terms) || terms.some((term) => typeof term !== "string" || !term)) {
    throw new TypeError("terms must be non-empty strings");
  }
  const offers = Array.isArray(firstRun?.offers) ? firstRun.offers : [];
  const states = componentState?.components && typeof componentState.components === "object"
    ? componentState.components
    : {};
  const matched = offers.filter((offer) => keywordMatch([
    offer?.id,
    offer?.display_name,
    offer?.kind,
    offer?.description,
    offer?.capabilities
  ], terms));
  const rows = matched.slice(0, limit).map((offer) => Object.freeze({
    id: offer.id,
    displayName: offer.display_name,
    kind: offer.kind,
    description: offer.description,
    installedStatus: states[offer.id]?.status ?? offer.installed_status ?? "unknown",
    activationPolicy: offer.activation_policy ?? "unknown",
    expensive: offer.expensive === true,
    requiresBuild: offer.requires_build === true,
    qualificationStatus: offer.target?.qualification_status ?? "unknown",
    sharedDependencyGroups: Object.freeze([...(offer.shared_dependency_groups ?? [])])
  }));
  return Object.freeze({
    items: Object.freeze(rows),
    total: matched.length,
    omitted: Math.max(0, matched.length - limit)
  });
}

export function settingsDefinitionsForArea(snapshot, area) {
  if (typeof area !== "string" || !area) throw new TypeError("area is required");
  const items = Array.isArray(snapshot?.items) ? snapshot.items : [];
  return Object.freeze(items.filter((item) => item?.definition?.area === area).map((item) => Object.freeze({
    key: item.definition.key,
    title: item.definition.title ?? item.definition.key,
    description: item.definition.description ?? "",
    allowedScopes: Object.freeze([...(item.definition.allowed_scopes ?? [])]),
    effectiveScope: item.effective_provenance?.scope ?? null,
    hasEffectiveValue: Object.hasOwn(item, "effective_value")
  })));
}

export function summarizeComponentState(componentState) {
  const entries = Object.values(
    componentState?.components && typeof componentState.components === "object"
      ? componentState.components
      : {}
  );
  const counts = {};
  for (const entry of entries) {
    const status = typeof entry?.status === "string" ? entry.status : "unknown";
    counts[status] = (counts[status] ?? 0) + 1;
  }
  return Object.freeze({ total: entries.length, counts: Object.freeze(counts) });
}

export function createSettingsWorkspaceLifecycle(reportError) {
  if (typeof reportError !== "function") throw new TypeError("reportError must be a function");
  let active = true;
  let suspended = false;
  let epoch = 0;
  let controller = null;
  return Object.freeze({
    run(context, operation, onSuccess, onFailure = () => {}) {
      if (typeof operation !== "function" || typeof onSuccess !== "function" || typeof onFailure !== "function") {
        throw new TypeError("lifecycle callbacks must be functions");
      }
      if (!active || suspended) return Promise.resolve();
      controller?.abort();
      controller = new AbortController();
      epoch += 1;
      const requestController = controller;
      const requestEpoch = epoch;
      return Promise.resolve()
        .then(() => operation(requestController.signal))
        .then((value) => {
          if (active && !suspended && epoch === requestEpoch) onSuccess(value);
        })
        .catch((error) => {
          if (error?.name === "AbortError" || !active || suspended || epoch !== requestEpoch) return;
          reportError(context, error);
          onFailure(error);
        });
    },
    suspend() {
      if (!active || suspended) return false;
      suspended = true;
      epoch += 1;
      controller?.abort();
      controller = null;
      return true;
    },
    resume() {
      if (!active || !suspended) return false;
      suspended = false;
      return true;
    },
    dispose() {
      if (!active) return false;
      active = false;
      suspended = false;
      epoch += 1;
      controller?.abort();
      controller = null;
      return true;
    }
  });
}

function routeButton(deps, label, workspace, tab, primary = false) {
  const control = button(label, `button${primary ? " primary" : " secondary"}`);
  control.dataset.focusKey = `settings.route.${workspace}.${tab}`;
  control.addEventListener("click", () => deps.navigate(workspace, tab));
  return control;
}

function statusChip(label, tone = "") {
  return element("span", `status-chip${tone ? ` ${tone}` : ""}`, label);
}

function workspaceHeader(kicker, title, description, state) {
  const header = element("header", "settings-workspace-header");
  const copy = element("div", "settings-workspace-heading");
  copy.append(
    element("span", "panel-kicker", kicker),
    element("h2", "", title),
    element("p", "", description)
  );
  const chips = element("div", "settings-workspace-chips");
  chips.append(
    state.status === "ready"
      ? statusChip("Loaded", "success")
      : state.status === "error"
        ? statusChip("Read unavailable", "danger")
        : statusChip("Reading", "warning")
  );
  header.append(copy, chips);
  return header;
}

function navigationPanel(deps, title, description, routes) {
  const panel = element("section", "panel settings-directory-panel");
  panel.append(
    element("span", "panel-kicker", "QUICK LINKS"),
    element("h3", "", title),
    element("p", "", description)
  );
  const actions = element("div", "settings-directory-actions");
  routes.forEach((route, index) => actions.append(routeButton(
    deps,
    route.label,
    route.workspace,
    route.tab,
    index === 0
  )));
  panel.append(actions);
  return panel;
}

function emptyNotice(title, description) {
  const notice = element("article", "settings-empty-notice");
  notice.append(element("strong", "", title), element("p", "", description));
  return notice;
}

function settingsAuthorityPanel(snapshot, area) {
  const definitions = settingsDefinitionsForArea(snapshot, area);
  const panel = element("section", "panel settings-authority-panel");
  if (!definitions.length) {panel.hidden=true;return panel;}
  panel.append(
    element("span", "panel-kicker", "SAVED DEFAULTS"),
    element("h3", "", `${readable(area)} defaults (${definitions.length})`),
    element("p", "", "Saved preferences for this section.")
  );
  const list = element("div", "settings-definition-list");
  for (const definition of definitions) {
    const row = element("article", "settings-definition-row");
    row.append(
      element("strong", "", definition.title),
      element("code", "", definition.key),
      element("p", "", boundedText(definition.description)),
      element("small", "", `Allowed scopes: ${definition.allowedScopes.join(", ") || "none declared"}; effective value: ${definition.hasEffectiveValue ? "present" : "not present"}.`)
    );
    list.append(row);
  }
  panel.append(list);
  return panel;
}

function capabilityPanel(catalog, terms, title, description) {
  const projection = selectSettingsCapabilities(catalog, terms);
  const panel = element("section", "panel settings-capability-panel");
  panel.append(
    element("span", "panel-kicker", "LIVE CAPABILITY CATALOG"),
    element("h3", "", `${title} (${projection.total})`),
    element("p", "", description)
  );
  const list = element("div", "settings-capability-list");
  for (const capability of projection.items) {
    const availability = capability.status?.availability ?? "unknown";
    const row = element("article", "settings-capability-row");
    const heading = element("div", "settings-row-heading");
    heading.append(
      element("code", "", capability.capability_id),
      statusChip(readable(availability), availability === "available" ? "success" : availability === "degraded" ? "warning" : "danger")
    );
    row.append(
      heading,
      element("p", "", boundedText(capability.summary)),
      element("small", "", `${capability.routes?.length ?? 0} public route(s) \u00b7 ${(capability.required_scopes ?? []).join(", ") || "no caller scopes"}`)
    );
    list.append(row);
  }
  if (!projection.items.length) {
    list.append(emptyNotice("No matching capability is declared.", "The capability catalog did not report a matching public surface."));
  }
  if (projection.omitted) list.append(element("p", "settings-bounded-note", `${projection.omitted} additional matching capabilities are omitted from this bounded view.`));
  panel.append(collapsedCatalog(title, list, projection.items.length, projection.total, "capability", "capabilities"));
  return panel;
}

// Long reference catalogs start collapsed; the heading keeps the count visible.
// The open state survives live re-renders for the rest of the page session.
const openCatalogs = new Set();

function collapsedCatalog(key, list, count, total, singular, plural) {
  if (count === 0) return list;
  const details = element("details", "settings-list-disclosure");
  details.open = openCatalogs.has(key);
  const shown = count < total ? `${count} of ${total}` : String(count);
  details.append(element("summary", "", `Show ${shown} ${total === 1 ? singular : plural}`), list);
  details.addEventListener("toggle", () => {
    if (details.open) openCatalogs.add(key);
    else openCatalogs.delete(key);
  });
  return details;
}

function componentPanel(firstRun, componentState, terms, title, description) {
  const projection = projectSettingsComponents(firstRun, componentState, terms);
  const panel = element("section", "panel settings-component-panel");
  panel.append(
    element("span", "panel-kicker", "OPTIONAL TOOLS"),
    element("h3", "", `${title} (${projection.total})`),
    element("p", "", description)
  );
  const list = element("div", "settings-component-list");
  for (const component of projection.items) {
    const row = element("article", "settings-component-row");
    const heading = element("div", "settings-row-heading");
    heading.append(
      element("strong", "", component.displayName),
      statusChip(readable(component.installedStatus), component.installedStatus === "installed" ? "success" : "")
    );
    row.append(
      heading,
      element("code", "", component.id),
      element("p", "", boundedText(component.description)),
      element("small", "", `${readable(component.kind)} \u00b7 ${readable(component.qualificationStatus)} \u00b7 ${component.activationPolicy === "on_demand" ? "starts only on demand" : readable(component.activationPolicy)}${component.expensive ? " \u00b7 expensive" : ""}${component.requiresBuild ? " \u00b7 build required" : ""}`)
    );
    list.append(row);
  }
  if (!projection.items.length) {
    list.append(emptyNotice("No matching optional component is cataloged.", "Only optional components managed by Agent Rocko are listed here."));
  }
  if (projection.omitted) list.append(element("p", "settings-bounded-note", `${projection.omitted} additional matching components are omitted from this bounded view.`));
  panel.append(collapsedCatalog(title, list, projection.items.length, projection.total, "component", "components"));
  return panel;
}

function metric(label, value, detail = "") {
  const card = element("article", "settings-truth-metric");
  card.append(element("span", "", label), element("strong", "", value));
  if (detail) card.append(element("small", "", detail));
  return card;
}

function systemTruthPanel(data) {
  const { componentCapabilities, firstRun, componentState, updates, capabilityCatalog } = data;
  const stateSummary = summarizeComponentState(componentState);
  const availableCapabilities = (capabilityCatalog?.capabilities ?? []).filter(
    (capability) => capability.status?.availability === "available"
  ).length;
  const panel = element("section", "panel settings-system-truth");
  panel.append(
    element("span", "panel-kicker", "INSTALLED SOFTWARE"),
    element("h3", "", "Runtime and updates"),
    element("p", "", "CLIs install and update only when you ask. Review other optional component installations in Models > Install.")
  );
  const grid = element("div", "settings-truth-grid");
  grid.append(
    metric("Python", firstRun?.python?.version ?? "unknown", firstRun?.python?.virtual_environment_policy ?? "policy unavailable"),
    metric("Base install", firstRun?.base_install ?? "unknown", firstRun?.explicit_selection_required === true ? "optional work requires selection" : "selection contract unavailable"),
    metric("Tracked components", stateSummary.total, Object.entries(stateSummary.counts).map(([key, value]) => `${key}: ${value}`).join(" \u00b7 ") || "no state rows"),
    metric("Pending component updates", updates?.requirements?.length ?? "Unavailable", "Optional component plans; CLI updates shown below"),
    metric("Available API capabilities", availableCapabilities, `${capabilityCatalog?.capabilities?.length ?? 0} total declared`),
    metric("Native execution", componentCapabilities?.native_execution_available === true ? "Available" : "Unavailable", componentCapabilities?.whole_product_replacement_installation_available === true ? "whole-product replacement declared" : "no whole-product replacement")
  );
  panel.append(grid);

  const storagePanel = element("section", "settings-update-list");
  storagePanel.append(element("h4", "", "Telemetry storage"));
  const storage = data.telemetryStorage;
  if (storage) {
    const mib = artifactSizeLabel;
    const pressure = storage.capacity_pressure;
    storagePanel.append(
      statusChip(pressure === "normal" ? "Within budget" : pressure === "warning" ? "Near capacity" : "Capacity reached", pressure === "normal" ? "" : "warning"),
      element("p", "", `${mib(storage.database_bytes)} of ${mib(storage.max_database_bytes)} · ${storage.segment_count} of ${storage.max_segments} history segments`),
      element("small", "", `Rollover target: ${mib(storage.max_segment_bytes)} or ${storage.max_events.toLocaleString()} events per segment. Older records stay searchable.`),
      element("p", "settings-bounded-note", pressure === "normal"
        ? "History is never automatically deleted. Back up the complete telemetry directory while Agent Rocko is stopped."
        : "Storage review is needed before collection reaches its bound. Existing history stays readable; Agent Rocko will not delete records to make space.")
    );
  } else {
    storagePanel.append(element("p", "settings-bounded-note", "Telemetry capacity is unavailable. Refresh to try again; a successful read is required to confirm its state."));
  }
  panel.append(storagePanel);

  const harnessPanel = element("section", "settings-update-list");
  harnessPanel.append(element("h4", "", "Harness storage"));
  if (data.harnessStorage) {
    const { graph, artifacts } = data.harnessStorage;
    const mib = artifactSizeLabel;
    const activeLimit = graph.archived_capsules_count_toward_limit === false && Number.isSafeInteger(graph.active_capsules);
    const agentSummary = activeLimit && Number.isSafeInteger(graph.max_retained_capsules)
      ? `${graph.active_capsules.toLocaleString()} of ${graph.max_capsules.toLocaleString()} active agents (${graph.capsules.toLocaleString()} of ${graph.max_retained_capsules.toLocaleString()} retained)`
      : `${graph.capsules.toLocaleString()} of ${graph.max_capsules.toLocaleString()} retained agents`;
    harnessPanel.append(
      statusChip(graph.pressure === "normal" && artifacts.pressure === "normal" ? "Within budget" : "Storage review needed", ""),
      element("p", "", `${agentSummary} · ${graph.events.toLocaleString()} of ${graph.max_events.toLocaleString()} graph stream events`),
      element("p", "", `${mib(artifacts.reserved_bytes)} of ${mib(artifacts.max_bytes)} reserved for harness evidence · ${artifacts.reserved_files.toLocaleString()} files`),
      // Source277: the evidence ledger's check after a start failed, so new writes are refused.
      ...(artifacts.ledger === "failed" ? [element("p", "settings-bounded-note", "The evidence ledger failed its check, so new evidence writes are stopped. Existing history stays readable. The operations log has the reason.")] : []),
      element("small", "", `${activeLimit ? "Archived agents do not count toward the active agent limit." : "Archived agents count toward capacity."} Reservations include interrupted writes. Evidence is never automatically deleted; new writes stop at the storage bound.`),
      element("p", "settings-bounded-note", "Back up retained state before storage maintenance. Graph snapshots preserve graph data; they do not replace a complete runtime backup.")
    );
  } else {
    harnessPanel.append(element("p", "settings-bounded-note", "Harness capacity is unavailable. Refresh to try again."));
  }
  panel.append(harnessPanel);

  const cliUpdates = updates?.upstream_cli_updates;
  if (cliUpdates && Array.isArray(cliUpdates.components)) {
    const cliList = element("div", "settings-update-list");
    cliList.append(
      element("h4", "", "CLI updates"),
      element(
        "p",
        "settings-bounded-note",
        "CLIs install and update only when you ask, in Runtime updates or by asking Rocko. Each gets the current stable release. Existing calls keep their version."
      )
    );
    for (const item of cliUpdates.components) {
      const row = element("article", "settings-update-row");
      row.dataset.cliUpdate = item.component_id;
      row.setAttribute("aria-live", "polite");
      row.append(
        element("strong", "", ({"cli.codex": "Codex SDK", "cli.grok": "Grok CLI", "cli.claude": "Claude Code (SDK)", "cli.antigravity": "Antigravity CLI"})[item.component_id] ?? item.component_id),
        statusChip(readable(item.update_phase ?? item.status), ["failed", "deferred", "cancelled"].includes(item.update_phase) ? "warning" : ""),
        element("p", "", `Installed ${item.installed_version ?? (cliUpdates.schema_version === 1 ? item.catalog_version : "not yet available")} · latest ${item.latest_version ?? (item.update_phase === "checking" ? "checking" : "not confirmed")}`),
        element("small", "", `Last confirmed: ${item.latest_version && item.checked_at_ns > 0 ? new Date(item.checked_at_ns / 1000000).toLocaleString() : "Not yet confirmed"} · ${readable(item.source)}`)
      );
      if(data.cliWatchNotice&&["checking","downloading","verifying","activating"].includes(item.update_phase))row.append(element("p","inline-notice",data.cliWatchNotice));
      if (item.detail) row.append(element("p", "settings-bounded-note", item.detail));
      cliList.append(row);
    }
    panel.append(cliList);
  }

  const requirements = Array.isArray(updates?.requirements) ? updates.requirements.slice(0, MAX_VISIBLE_UPDATES) : [];
  const updateList = element("div", "settings-update-list");
  if (!updates) {
    updateList.append(emptyNotice("Update status unavailable", "Other settings remain available. Choose Refresh to try this status read again."));
  } else if (!requirements.length) {
    updateList.append(emptyNotice("No optional component update requirement is reported.", "Optional component installations remain explicit. CLI updates are reported separately above."));
  } else {
    for (const requirement of requirements) {
      const row = element("article", "settings-update-row");
      row.append(
        element("strong", "", requirement.id),
        statusChip(readable(requirement.action), requirement.action === "blocked_unqualified" ? "warning" : ""),
        element("p", "", boundedText(requirement.reason)),
        element("small", "", `Qualification: ${readable(requirement.qualification_status)}${requirement.required_version ? ` \u00b7 version ${requirement.required_version}` : ""}`)
      );
      updateList.append(row);
    }
    const omitted = Math.max(0, (updates?.requirements?.length ?? 0) - requirements.length);
    if (omitted) updateList.append(element("p", "settings-bounded-note", `${omitted} more updates are not shown.`));
  }
  panel.append(updateList);
  return panel;
}

function advancedTruthPanel(data) {
  const { manifest, componentCapabilities, capabilityCatalog } = data;
  const panel = element("section", "panel settings-advanced-truth");
  panel.append(
    element("span", "panel-kicker", "API CONTRACT"),
    element("h3", "", manifest?.package_version ?? "Contract package unavailable"),
    element("p", "", "Contract identities and runtime boundaries are reported by Agent Rocko. This view intentionally provides no raw shell or unbounded diagnostic command surface.")
  );
  const grid = element("div", "settings-truth-grid");
  grid.append(
    metric("API version", capabilityCatalog?.api_version ?? "unknown", `${capabilityCatalog?.capabilities?.length ?? 0} capabilities`),
    metric("API description size (bytes)", manifest?.openapi?.size_bytes ?? "unknown", manifest?.openapi?.sha256 ? `SHA-256 ${manifest.openapi.sha256}` : "digest unavailable"),
    metric("Example size (bytes)", manifest?.examples?.size_bytes ?? "unknown", manifest?.examples?.sha256 ? `SHA-256 ${manifest.examples.sha256}` : "digest unavailable"),
    metric("Public schemas", manifest?.schemas?.length ?? 0, "Available API definitions"),
    metric("One default Python runtime", componentCapabilities?.one_python_default === true ? "Yes" : "No", componentCapabilities?.base_is_lean === true ? "Small base installation" : "base policy unavailable"),
    metric("Large jobs start automatically", componentCapabilities?.automatic_expensive_work === false ? "No" : "Unknown", "Only explicitly approved work can start")
  );
  panel.append(grid);
  return panel;
}

function loadingPanel() {
  return loadingState("Loading settings and software information…",{element,className:"settings-loading-panel"});
}

function errorPanel(error, retry) {
  return errorState(error,{element,className:"settings-error-panel",fallback:"Settings could not be loaded.",onRetry:retry,focusKey:"settings.specialized.retry"});
}

const PAGE_CONFIGS = Object.freeze({
  intelligence: Object.freeze({
    area: "intelligence",
    kicker: "INTELLIGENCE SETTINGS",
    title: "AI connections and agent settings",
    description: "Connect accounts, choose models and manage your agents using the links below.",
    routes: Object.freeze([
      { label: "Open Chat", workspace: "chat", tab: "conversation" },
      { label: "Manage agent", workspace: "chat", tab: "manage" },
      { label: "Model Library", workspace: "models", tab: "library" },
      { label: "Load local model", workspace: "models", tab: "load" },
      { label: "Model Routes", workspace: "models", tab: "routes" },
      { label: "Model Playground", workspace: "models", tab: "playground" }
    ])
  }),
  creation: Object.freeze({
    area: "creation",
    kicker: "CREATION SETTINGS",
    title: "Creative tools and defaults",
    description: "Open a studio to choose models, make media or edit a project.",
    routes: Object.freeze([
      { label: "Open Creator Studio", workspace: "create", tab: "studio" },
      { label: "Speech", workspace: "create", tab: "speech" },
      { label: "Image & Video", workspace: "create", tab: "visual" },
      { label: "Music & Audio", workspace: "create", tab: "audio" },
      { label: "Audio Edit & Finish", workspace: "create", tab: "finish" },
      { label: "Comfy Workflows", workspace: "create", tab: "workflows" },
      { label: "Media Library", workspace: "media", tab: "library" },
      { label: "Video Editor", workspace: "projects", tab: "video" }
    ])
  }),
  system: Object.freeze({
    area: "system",
    kicker: "SYSTEM SETTINGS",
    title: "Updates, storage and recovery",
    description: "Check installed software, apply updates, manage storage and connect remote apps.",
    routes: Object.freeze([
      { label: "Add or update software", workspace: "models", tab: "install" },
      { label: "Manage Engines", workspace: "models", tab: "engines" },
      { label: "Unified API", workspace: "api", tab: "server" },
      { label: "Remote Clients", workspace: "api", tab: "clients" },
      { label: "Live resources", workspace: "operations", tab: "observe" },
      { label: "Logs and diagnostics", workspace: "operations", tab: "investigate" }
    ])
  }),
  advanced: Object.freeze({
    area: "advanced",
    kicker: "ADVANCED SETTINGS",
    title: "Developer tools and diagnostics",
    description: "Inspect API documentation, compatibility information and detailed system status.",
    routes: Object.freeze([
      { label: "Open API Documentation", workspace: "api", tab: "documentation" },
      { label: "Explore API Routes", workspace: "api", tab: "routes" },
      { label: "Govern", workspace: "operations", tab: "govern" },
      { label: "Investigate", workspace: "operations", tab: "investigate" },
      { label: "Capacity", workspace: "models", tab: "capacity" },
      { label: "Routes & Compatibility", workspace: "models", tab: "routes" }
    ])
  })
});

function createRenderer(deps, kind) {
  const config = PAGE_CONFIGS[kind];
  return function renderSettingsWorkspace() {
    const lifecycle = createSettingsWorkspaceLifecycle(deps.reportError);
    const state = { status: "loading", error: null, data: null,cliWatchNotice:null };
    // One live Accounts panel per Intelligence workspace; it owns its state.
    let accountsPanel = null;
    let runtimeUpdatesPanel = null;
    function runtimeUpdates() {
      if (!deps.runtimeUpdateClient || !deps.runtimeUpdateMonitor) return null;
      runtimeUpdatesPanel ??= createRuntimeUpdatePanel({client: deps.runtimeUpdateClient,
        monitor: deps.runtimeUpdateMonitor, navigate: deps.navigate, onJobsChanged: refreshCliUpdates});
      return runtimeUpdatesPanel.element;
    }
    // Source283: one live cleanup preview panel per System workspace; it owns its status reads.
    let retentionPanel = null;
    function retentionPreview() {
      if (typeof deps.operationsClient?.retentionPreview !== "function") return null;
      retentionPanel ??= createRetentionPreviewPanel({client: deps.operationsClient, reportError: deps.reportError});
      return retentionPanel.element;
    }
    // storage-engine part 2: one live Storage panel per System workspace, above the read-only evidence preview.
    let storagePanel = null;
    function storage() {
      if (typeof deps.applicationClient?.invoke !== "function") return null;
      storagePanel ??= createStoragePanel({applicationClient: deps.applicationClient, reportError: deps.reportError,
        shutdown: deps.shutdown});
      return storagePanel.element;
    }
    function accounts() {
      if (typeof deps.applicationClient?.invoke !== "function") return null;
      accountsPanel ??= createConnectorAccountsPanel({
        applicationClient: deps.applicationClient,
        getAgentChoices: deps.getAgentChoices,
        notify: typeof deps.notify === "function" ? deps.notify : () => {},
        reportError: deps.reportError
      });
      return accountsPanel.element;
    }
    let updateTimer = null;
    let updateReads = 0;
    function clearUpdateTimer() { clearTimeout(updateTimer); updateTimer = null; }
    // A requested update starts and ends outside this page's own snapshot.
    function refreshCliUpdates() {
      if (kind !== "system" || state.status !== "ready") return;
      clearUpdateTimer();
      lifecycle.run("CLI update status", (signal) => deps.componentsClient.updates({ componentIds: null, signal }), (updates) => {
        state.data.updates = updates;
        updateReads = 0;
        state.cliWatchNotice = null;
        draw();
        watchCliUpdates();
      }, () => {});
    }
    function watchCliUpdates() {
      clearUpdateTimer();
      if (kind !== "system" || !state.data?.updates?.upstream_cli_updates?.components?.some(
        (item) => ["checking", "downloading", "verifying", "activating"].includes(item.update_phase)
      )) return;
      if(updateReads>=150){state.cliWatchNotice="Status is not refreshing. The last reported update may still be running; press Refresh to check.";draw();return;}
      updateTimer = setTimeout(() => {
        updateReads += 1;
        lifecycle.run("CLI update status", (signal) => deps.componentsClient.updates({ componentIds: null, signal }), (updates) => {
          const changed = JSON.stringify(state.data.updates.upstream_cli_updates) !== JSON.stringify(updates.upstream_cli_updates);
          state.data.updates = updates;
          state.cliWatchNotice=null;
          if (changed) draw();
          watchCliUpdates();
        }, () => { state.cliWatchNotice="Status is not refreshing after a failed read. The last reported update may still be running; press Refresh to check.";draw(); });
      }, 3000);
    }

    function draw() {
      const root = element("section", `settings-specialized settings-${kind}`);
      root.dataset.settingsWorkspace = kind;
      root.append(workspaceHeader(config.kicker, config.title, config.description, state));
      root.append(navigationPanel(
        deps,
        kind === "creation" ? "Choose a creative tool" : "Open a workspace",
        "Choose where to view or change these settings.",
        config.routes
      ));
      const independent=kind==="intelligence"?accounts():kind==="system"?runtimeUpdates():null;
      if(independent)root.append(independent);
      if (state.status === "loading") root.append(loadingPanel());
      else if (state.status === "error") root.append(errorPanel(state.error, load));
      else if (kind === "intelligence") {
        root.append(
          settingsAuthorityPanel(state.data.settings, config.area),
          capabilityPanel(state.data.capabilityCatalog, INTELLIGENCE_TERMS, "Intelligence capabilities", "Availability, public routes, and required caller scopes come directly from the unified capability catalog."),
          componentPanel(state.data.firstRun, state.data.componentState, INTELLIGENCE_TERMS, "Intelligence component packs", "Definitions, installation state, qualification, cost class, and on-demand policy remain separate from model loading and live agent identity.")
        );
      } else if (kind === "creation") {
        root.append(
          settingsAuthorityPanel(state.data.settings, config.area),
          capabilityPanel(state.data.capabilityCatalog, CREATION_TERMS, "Creative capabilities", "Browse the creative tools available through Speech, image and video engines, ComfyUI, Media, the video editor and Canvas."),
          componentPanel(state.data.firstRun, state.data.componentState, CREATION_TERMS, "Creative component packs", "Optional creator engines remain shared, qualified, explicit, and on demand. Per-job engine fields stay in Create.")
        );
      } else if (kind === "system") {
        root.append(
          settingsAuthorityPanel(state.data.settings, config.area),
          systemTruthPanel({...state.data,cliWatchNotice:state.cliWatchNotice}),
          ...[storage(), retentionPreview()].filter(Boolean)
        );
      } else {
        root.append(
          settingsAuthorityPanel(state.data.settings, config.area),
          advancedTruthPanel(state.data),
          capabilityPanel(state.data.capabilityCatalog, [], "All public capabilities", "These are the APIs available to the app and remote clients. Internal worker ports and installation paths are not shown.")
        );
      }
      const refresh = button("Refresh", "button secondary");
      refresh.dataset.focusKey = `settings.${kind}.refresh`;
      refresh.disabled = state.status === "loading";
      refresh.addEventListener("click", load);
      const footer = element("footer", "settings-workspace-footer");
      footer.append(refresh, element("small", "", kind === "system"
        ? state.cliWatchNotice || "CLI progress refreshes while an update is active. Reads stop when this tab is hidden or closed."
        : "Manual read only · requests abort when this tab is hidden or closed"));
      root.append(footer);
      const focused=document.activeElement;
      deps.panel().replaceChildren(root);
      if(focused?.isConnected)focused.focus?.({preventScroll:true});
    }

    async function operation(signal) {
      const optional=(pending,context)=>pending.catch(error=>{if(signal.aborted)throw error;deps.reportError(context,error);return null;});
      const reads={settings:deps.settingsClient.readEffective({scopes:deps.settingsScopes,area:config.area,limit:100,signal}),
        capabilityCatalog:deps.apiClient.discover({includeUnavailable:true,signal})};
      if(kind!=="advanced")Object.assign(reads,{firstRun:deps.componentsClient.firstRun({signal}),componentState:deps.componentsClient.state({signal})});
      if(kind==="system")Object.assign(reads,{
        componentCapabilities:deps.componentsClient.capabilities({signal}),
        updates:optional(deps.componentsClient.updates({componentIds:null,signal}),"settings.updates"),
        telemetryStorage:optional(deps.operationsClient.readTelemetryStorage({signal}),"settings.telemetry-storage"),
        harnessStorage:optional(deps.operationsClient.readHarnessStorage({signal}),"settings.harness-storage")});
      if(kind==="advanced")Object.assign(reads,{manifest:deps.apiClient.manifest({signal}),componentCapabilities:deps.componentsClient.capabilities({signal})});
      return Object.fromEntries(await Promise.all(Object.entries(reads).map(async([name,pending])=>[name,await pending])));
    }

    function load() {
      clearUpdateTimer();
      updateReads = 0;
      state.cliWatchNotice=null;
      state.status = "loading";
      state.error = null;
      draw();
      lifecycle.run(`${readable(kind)} Settings snapshot`, operation, (data) => {
        state.data = data;
        state.status = "ready";
        draw();
        watchCliUpdates();
      }, (error) => {
        state.error = error;
        state.status = "error";
        draw();
      });
    }

    load();
    return Object.freeze({
      dispose: () => { clearUpdateTimer(); accountsPanel?.dispose();runtimeUpdatesPanel?.dispose();retentionPanel?.dispose();storagePanel?.dispose(); return lifecycle.dispose(); },
      suspend: () => { clearUpdateTimer(); accountsPanel?.suspend?.();runtimeUpdatesPanel?.suspend(); return lifecycle.suspend(); },
      resume: () => {
        const resumed = lifecycle.resume();
        if (resumed) {accountsPanel?.resume?.();runtimeUpdatesPanel?.resume(); load();}
        return resumed;
      },
      onProductState: null
    });
  };
}

function requiredMethod(owner, name, label) {
  if (!owner || typeof owner[name] !== "function") {
    throw new TypeError(`${label} must expose ${name}()`);
  }
}

function normalizedScopes(value) {
  const selected = value ?? DEFAULT_SETTINGS_SCOPES;
  if (!Array.isArray(selected) || selected.length < 1 || selected.length > 6 ||
      selected.some((scope) => typeof scope !== "string" || !scope.includes(":"))) {
    throw new TypeError("settingsScopes must contain one to six explicit scopes");
  }
  return Object.freeze([...selected]);
}

export function createSettingsWorkspaceRenderers(dependencies) {
  if (typeof dependencies?.panel !== "function") throw new TypeError("panel must be a function");
  if (typeof dependencies?.navigate !== "function") throw new TypeError("navigate must be a function");
  if (typeof dependencies?.reportError !== "function") throw new TypeError("reportError must be a function");
  requiredMethod(dependencies.apiClient, "discover", "apiClient");
  requiredMethod(dependencies.apiClient, "manifest", "apiClient");
  for (const method of ["capabilities", "firstRun", "state", "updates"]) {
    requiredMethod(dependencies.componentsClient, method, "componentsClient");
  }
  requiredMethod(dependencies.settingsClient, "readEffective", "settingsClient");
  requiredMethod(dependencies.operationsClient, "readTelemetryStorage", "operationsClient");
  requiredMethod(dependencies.operationsClient, "readHarnessStorage", "operationsClient");
  const deps = Object.freeze({
    panel: dependencies.panel,
    navigate: dependencies.navigate,
    reportError: dependencies.reportError,
    apiClient: dependencies.apiClient,
    componentsClient: dependencies.componentsClient,
    settingsClient: dependencies.settingsClient,
    operationsClient: dependencies.operationsClient,
    applicationClient: dependencies.applicationClient ?? null,
    getAgentChoices: typeof dependencies.getAgentChoices === "function" ? dependencies.getAgentChoices : undefined,
    shutdown: typeof dependencies.shutdown === "function" ? dependencies.shutdown : null,
    notify: dependencies.notify ?? (()=>{}),
    runtimeUpdateClient: dependencies.runtimeUpdateClient ?? null,
    runtimeUpdateMonitor: dependencies.runtimeUpdateMonitor ?? null,
    settingsScopes: normalizedScopes(dependencies.settingsScopes)
  });
  return Object.freeze({
    intelligence: createRenderer(deps, "intelligence"),
    creation: createRenderer(deps, "creation"),
    system: createRenderer(deps, "system"),
    advanced: createRenderer(deps, "advanced")
  });
}
