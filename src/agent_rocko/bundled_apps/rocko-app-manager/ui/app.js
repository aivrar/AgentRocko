const APP_ID = "rocko-app-manager";

const APP_ID_RE = /^[a-z0-9][a-z0-9-]{1,63}$/;
const TOOL_NAME_RE = /^[a-z][a-z0-9_]{0,47}$/;
const SEMVER_RE = /^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?$/;
const PINNED_REQ_RE = /^[A-Za-z0-9][A-Za-z0-9._-]{0,127}==[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$/;
const REPO_SLUG_RE = /^[A-Za-z0-9_.-]{1,100}\/[A-Za-z0-9_.-]{1,100}$/;
const PLACEHOLDER_UPSTREAM_COMMIT = "0".repeat(40);

let sessionNonce = null;
let hostOrigin = "*";
let stateRevision = 1;
let lastInvokedTool = "";
let currentState = {
  pinned_apps: ["rocko-app-manager"],
  bookmarks: [],
  blueprints: [],
  workspace_note: "",
};
let recentActivity = [];

let activeRecipe = "blank-ui";
let appIdManuallyEdited = false;
let builderTools = [
  { name: "get_state", handler: "state.get", description: "Read saved app state." },
  { name: "save_state", handler: "state.put", description: "Update saved app state." },
];

const pillEl = document.getElementById("codrive-pill");
const statusEl = document.getElementById("status-line");
const pinsList = document.getElementById("pins-list");
const bookmarksList = document.getElementById("bookmarks-list");
const activityList = document.getElementById("activity-list");
const pinForm = document.getElementById("pin-form");
const pinInput = document.getElementById("pin-input");
const noteInput = document.getElementById("note-input");
const saveNoteBtn = document.getElementById("save-note-btn");
const resetBtn = document.getElementById("reset-btn");
const bookmarkForm = document.getElementById("bookmark-form");
const repoInput = document.getElementById("repo-input");
const kindInput = document.getElementById("kind-input");
const bookmarkNoteInput = document.getElementById("bookmark-note-input");
const tabButtons = Array.from(document.querySelectorAll(".tab-btn"));
const panels = Array.from(document.querySelectorAll("[data-panel]"));

const recipeButtons = Array.from(document.querySelectorAll("[data-recipe]"));
const bName = document.getElementById("b-name");
const bAppId = document.getElementById("b-app-id");
const bVersion = document.getElementById("b-version");
const bUpstreamWrap = document.getElementById("b-upstream-wrap");
const bUpstream = document.getElementById("b-upstream");
const bDesc = document.getElementById("b-desc");
const bComponentsWrap = document.getElementById("b-components-wrap");
const bComponentsBox = document.getElementById("b-components");
const bPythonWrap = document.getElementById("b-python-wrap");
const bPyVersion = document.getElementById("b-py-version");
const bReqs = document.getElementById("b-reqs");
const bIsolate = document.getElementById("b-isolate");
const bSourceBuilds = document.getElementById("b-source-builds");
const bGpu = document.getElementById("b-gpu");
const bMinVram = document.getElementById("b-min-vram");
const bMaxTimeout = document.getElementById("b-max-timeout");
const bPermsBox = document.getElementById("b-perms");
const bToolName = document.getElementById("b-tool-name");
const bToolHandler = document.getElementById("b-tool-handler");
const bToolDesc = document.getElementById("b-tool-desc");
const bAddToolBtn = document.getElementById("b-add-tool-btn");
const bToolsList = document.getElementById("b-tools-list");
const bNotes = document.getElementById("b-notes");
const bChecklistBox = document.getElementById("b-checklist");
const bIssues = document.getElementById("b-issues");
const bValidPill = document.getElementById("builder-valid-pill");
const bManifestPreview = document.getElementById("b-manifest-preview");
const bSaveBtn = document.getElementById("b-save-btn");
const bCopyPromptBtn = document.getElementById("b-copy-prompt-btn");
const bCopyManifestBtn = document.getElementById("b-copy-manifest-btn");
const bStatusLine = document.getElementById("b-status-line");
const bSavedList = document.getElementById("b-saved-list");

function slugify(value) {
  return String(value || "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 64);
}

function normalizeState(raw, { isReset = false } = {}) {
  const s = raw && typeof raw === "object" ? raw : {};
  const emptyAfterReset = isReset || (Object.keys(s).length === 0 && stateRevision > 1);
  return {
    pinned_apps: Array.isArray(s.pinned_apps)
      ? s.pinned_apps.map(String).filter(Boolean)
      : emptyAfterReset
        ? []
        : ["rocko-app-manager"],
    bookmarks: Array.isArray(s.bookmarks)
      ? s.bookmarks.filter((b) => b && typeof b.repo === "string")
      : [],
    blueprints: Array.isArray(s.blueprints)
      ? s.blueprints.filter((bp) => bp && typeof bp.app_id === "string")
      : [],
    workspace_note: typeof s.workspace_note === "string" ? s.workspace_note : "",
  };
}

function invokeTool(tool, args) {
  if (!sessionNonce) {
    statusEl.textContent = "Waiting for Rocko bridge...";
    bStatusLine.textContent = "Waiting for Rocko bridge...";
    return;
  }
  lastInvokedTool = tool;
  statusEl.textContent = tool === "reset_workspace_state" ? "Resetting..." : "Saving...";
  bStatusLine.textContent = tool === "reset_workspace_state" ? "Resetting..." : "Saving...";
  window.parent.postMessage(
    {
      protocol: "rocko-app-bridge",
      version: 1,
      type: "app.invoke",
      app_id: APP_ID,
      session_nonce: sessionNonce,
      request_id: `req-${Date.now()}-${Math.random().toString(16).slice(2, 8)}`,
      tool,
      arguments: args,
      expected_revision: stateRevision,
    },
    hostOrigin
  );
}

function getCheckedValues(container) {
  return Array.from(container.querySelectorAll('input[type="checkbox"]:checked')).map((el) => el.value);
}

function setCheckedValues(container, values) {
  const set = new Set(values || []);
  for (const el of container.querySelectorAll('input[type="checkbox"]')) {
    el.checked = set.has(el.value);
  }
}

function recipeTier(recipe) {
  if (recipe === "creative-shared") return 1;
  if (recipe === "wrap-github" || recipe === "custom-python") return 2;
  return 0;
}

function parseRequirements(rawText) {
  return String(rawText || "")
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter((line) => line && !line.startsWith("#"));
}

function buildManifestAndCheck() {
  const tier = recipeTier(activeRecipe);
  const appId = bAppId.value.trim().toLowerCase();
  const name = bName.value.trim() || "My Rocko App";
  const version = bVersion.value.trim() || "0.1.0";
  const description = bDesc.value.trim();
  const upstream = bUpstream.value.trim();
  const components = tier >= 1 ? getCheckedValues(bComponentsBox) : [];
  const pyVersion = tier === 2 && bPyVersion ? bPyVersion.value : "3.14.7";
  const allowSourceBuilds = tier === 2 && bSourceBuilds ? Boolean(bSourceBuilds.checked) : false;
  const usesGpu = tier >= 1 && bGpu ? Boolean(bGpu.checked) : false;
  const minVramMb = usesGpu && bMinVram ? Math.max(0, Math.min(262144, parseInt(bMinVram.value || "0", 10) || 0)) : 0;
  const maxTimeoutS = bMaxTimeout ? Math.max(60, Math.min(86400, parseInt(bMaxTimeout.value || "3600", 10) || 3600)) : 3600;
  const isolate = tier === 2 ? Boolean(bIsolate.checked) : false;
  const reqs = tier === 2 ? parseRequirements(bReqs.value) : [];
  const perms = getCheckedValues(bPermsBox);
  const checklistDone = getCheckedValues(bChecklistBox);

  const issues = [];
  if (!name || name.length > 80) {
    issues.push("App Name must be 1–80 characters.");
  }
  if (!APP_ID_RE.test(appId)) {
    issues.push("App ID must be 2–64 lowercase letters, digits, or hyphens (starting with letter/digit).");
  }
  if (!SEMVER_RE.test(version)) {
    issues.push("Version must be valid semver (e.g. 0.1.0).");
  }
  if (description.length > 500) {
    issues.push("Description must be at most 500 characters.");
  }
  const upstreamValid =
    REPO_SLUG_RE.test(upstream) &&
    !upstream.toLowerCase().endsWith(".") &&
    !upstream.toLowerCase().endsWith(".git");
  if (activeRecipe === "wrap-github" && !upstreamValid) {
    issues.push("Enter a valid upstream GitHub repo as owner/repo (without .git) when using the Wrap External GitHub Repo recipe.");
  }
  if (activeRecipe === "creative-shared" && !components.length) {
    issues.push("Select at least one shared Rocko component for a Tier 1 Creative Tool.");
  }
  if (tier === 2 && !reqs.length && !isolate) {
    issues.push("Tier 2 apps must declare at least one pinned Python requirement unless Strict full isolation (isolate_from_shared) is checked.");
  }
  if (isolate && components.length > 0) {
    issues.push("Strict full isolation (isolate_from_shared) cannot be combined with shared Rocko components.");
  }
  if (components.length && !perms.includes("component.use")) {
    issues.push("Add the component.use permission when linking shared Rocko components.");
  }
  if (usesGpu && !perms.includes("gpu.use")) {
    issues.push("Add the gpu.use permission when reserving GPU resources.");
  }
  if (reqs.length > 64) {
    issues.push("Declare at most 64 Python requirements in a blueprint.");
  }
  for (const req of reqs) {
    if (!PINNED_REQ_RE.test(req)) {
      issues.push(`Requirement "${req}" must be exact-pinned as package==version.`);
    }
  }
  if (!builderTools.length) {
    issues.push("Add at least one tool so Rocko and Canvas can co-drive this app.");
  }
  if (builderTools.length > 32) {
    issues.push("Define at most 32 tools in a blueprint.");
  }
  const notesText = bNotes.value.trim();
  if (notesText.length > 2000) {
    issues.push("Build instructions must be at most 2,000 characters.");
  }
  for (const t of builderTools) {
    if (t.handler === "python" && tier === 0) {
      issues.push(`Tool "${t.name}" uses python handler — switch to a Tier 1 or Tier 2 recipe.`);
    }
    if (t.handler === "state.get" && !perms.includes("data.read")) {
      issues.push(`Tool "${t.name}" (state.get) requires the data.read permission.`);
    }
    if ((t.handler === "state.put" || t.handler === "state.delete") && !perms.includes("data.write")) {
      issues.push(`Tool "${t.name}" (${t.handler}) requires the data.write permission.`);
    }
  }

  const toolsSpec = builderTools.map((t) => {
    let toolPerms = [];
    if (t.handler === "state.get") {
      toolPerms = perms.includes("data.read") ? ["data.read"] : [];
    } else if (t.handler === "state.put" || t.handler === "state.delete") {
      toolPerms = perms.includes("data.write") ? ["data.write"] : [];
    } else if (t.handler === "python") {
      toolPerms = perms.slice();
    }
    return {
      name: t.name,
      description: t.description || `Run ${t.name}.`,
      handler: t.handler,
      input_schema: { type: "object", properties: {}, additionalProperties: false },
      output_schema: { type: "object", properties: {}, additionalProperties: false },
      permissions: toolPerms,
    };
  });

  const sourceSpec =
    activeRecipe === "wrap-github" && upstreamValid
      ? {
          kind: "wrapped",
          upstream_repository: upstream,
          upstream_commit: PLACEHOLDER_UPSTREAM_COMMIT,
        }
      : { kind: "local" };

  const manifest = {
    schema_version: 1,
    app_id: appId || "my-rocko-app",
    name: name.slice(0, 80),
    version,
    tier,
    uses_rocko_components: components,
    isolate_from_shared: isolate,
    ui: { entrypoint: "ui/index.html" },
    permissions: perms,
    tools: toolsSpec,
    source: sourceSpec,
  };
  if (description) {
    manifest.description = description;
  }

  if (tier >= 1) {
    manifest.python = {
      version: pyVersion,
      entrypoint: "src/main.py",
      requirements: reqs,
    };
    if (allowSourceBuilds) {
      manifest.python.allow_source_builds = true;
    }
    if (usesGpu || maxTimeoutS !== 3600) {
      manifest.resources = {
        gpu: usesGpu,
        min_vram_mb: minVramMb,
        max_timeout_seconds: maxTimeoutS,
      };
    }
  }

  const manifestJson = JSON.stringify(manifest, null, 2);
  if (manifestJson.length > 16000) {
    issues.push("Generated rocko-app.json exceeds 16,000 characters.");
  }

  return {
    manifest,
    manifestJson,
    issues,
    blueprint: {
      app_id: manifest.app_id,
      name: manifest.name,
      version: manifest.version,
      description: manifest.description || "",
      recipe: activeRecipe,
      tier,
      upstream_repo: upstream,
      uses_rocko_components: components,
      isolate_from_shared: isolate,
      requirements: reqs,
      permissions: perms,
      tools_summary: builderTools.map((t) => `${t.name} (${t.handler}): ${t.description}`),
      notes: notesText,
      manifest_json: manifestJson,
      checklist_done: checklistDone,
    },
  };
}

function buildHandoffPrompt(bp) {
  const lines = [
    `Read my saved Rocko App blueprint "${bp.app_id}" from rocko-app-manager using get_workspace_state.`,
    `App: ${bp.name} (${bp.app_id}) · Recipe: ${bp.recipe} · Tier ${bp.tier}`,
  ];
  if (bp.upstream_repo) lines.push(`Upstream repo to wrap: ${bp.upstream_repo}`);
  if (bp.uses_rocko_components && bp.uses_rocko_components.length) {
    lines.push(`Shared Rocko components: ${bp.uses_rocko_components.join(", ")}`);
  }
  if (bp.requirements && bp.requirements.length) {
    lines.push(`Pinned extra packages: ${bp.requirements.join(", ")}`);
  }
  if (bp.notes) lines.push(`Notes: ${bp.notes}`);
  lines.push(
    bp.recipe === "wrap-github"
      ? "Wrap the upstream repo into apps/" + bp.app_id + ", wire the sandboxed Canvas UI and tools from manifest_json, test it locally, and run publish_preview when ready."
      : "Scaffold apps/" + bp.app_id + " using manifest_json, build the sandboxed Canvas UI and tools, verify it live in Canvas + SQLite, and run publish_preview when ready."
  );
  return lines.join("\n");
}

function copyText(text, label) {
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard
      .writeText(text)
      .then(() => {
        bStatusLine.textContent = `Copied ${label} to clipboard.`;
      })
      .catch(() => {
        bStatusLine.textContent = `Could not access clipboard — copy directly from preview.`;
      });
  } else {
    bStatusLine.textContent = `Clipboard unavailable in sandbox — copy directly from preview.`;
  }
}

function syncRecipeVisibility() {
  const tier = recipeTier(activeRecipe);
  for (const btn of recipeButtons) {
    btn.setAttribute("aria-pressed", String(btn.dataset.recipe === activeRecipe));
  }
  bUpstreamWrap.classList.toggle("hidden", activeRecipe !== "wrap-github");
  bComponentsWrap.classList.toggle("hidden", tier === 0);
  bPythonWrap.classList.toggle("hidden", tier !== 2);
}

function renderBuilderTools() {
  bToolsList.replaceChildren();
  if (!builderTools.length) {
    const empty = document.createElement("div");
    empty.className = "empty";
    empty.textContent = "No tools defined yet. Add at least one tool above.";
    bToolsList.append(empty);
    return;
  }
  builderTools.forEach((tool, idx) => {
    const row = document.createElement("div");
    row.className = "item";
    const main = document.createElement("div");
    main.className = "item-main";
    const title = document.createElement("div");
    title.className = "item-title";
    const badge = document.createElement("span");
    badge.className = tool.handler === "python" ? "badge tier2" : "badge";
    badge.textContent = tool.handler;
    title.append(badge, document.createTextNode(" " + tool.name));
    const meta = document.createElement("span");
    meta.className = "item-meta";
    meta.textContent = tool.description || "Schema-validated app tool";
    main.append(title, meta);

    const rmBtn = document.createElement("button");
    rmBtn.type = "button";
    rmBtn.className = "btn secondary";
    rmBtn.textContent = "Remove";
    rmBtn.addEventListener("click", () => {
      builderTools = builderTools.filter((_, i) => i !== idx);
      renderBuilder();
    });
    row.append(main, rmBtn);
    bToolsList.append(row);
  });
}

function renderBuilder() {
  syncRecipeVisibility();
  renderBuilderTools();
  const { manifestJson, issues } = buildManifestAndCheck();
  bManifestPreview.textContent = manifestJson;

  if (issues.length) {
    bValidPill.textContent = `${issues.length} issue${issues.length === 1 ? "" : "s"} to fix`;
    bValidPill.className = "pill warn";
    bIssues.classList.remove("hidden");
    bIssues.replaceChildren();
    for (const msg of issues) {
      const line = document.createElement("div");
      line.textContent = "• " + msg;
      bIssues.append(line);
    }
  } else {
    bValidPill.textContent = `Valid Tier ${recipeTier(activeRecipe)} v1 manifest`;
    bValidPill.className = "pill ok";
    bIssues.classList.add("hidden");
    bIssues.replaceChildren();
  }
}

function loadBlueprintIntoEditor(bp) {
  activeRecipe = bp.recipe || "blank-ui";
  appIdManuallyEdited = true;
  bName.value = bp.name || "";
  bAppId.value = bp.app_id || "";
  bVersion.value = bp.version || "0.1.0";
  bDesc.value = bp.description || "";
  bUpstream.value = bp.upstream_repo || "";
  setCheckedValues(bComponentsBox, bp.uses_rocko_components || []);
  bReqs.value = (bp.requirements || []).join("\n");
  bIsolate.checked = Boolean(bp.isolate_from_shared);
  setCheckedValues(bPermsBox, bp.permissions || ["data.read", "data.write"]);
  setCheckedValues(bChecklistBox, bp.checklist_done || []);
  bNotes.value = bp.notes || "";

  let parsedTools = [];
  if (bPyVersion) bPyVersion.value = "3.14.7";
  if (bSourceBuilds) bSourceBuilds.checked = false;
  if (bGpu) bGpu.checked = false;
  if (bMinVram) bMinVram.value = "0";
  if (bMaxTimeout) bMaxTimeout.value = "3600";

  if (bp.manifest_json) {
    try {
      const parsed = JSON.parse(bp.manifest_json);
      if (parsed.python && typeof parsed.python === "object") {
        if (bPyVersion && typeof parsed.python.version === "string") {
          const optExists = Array.from(bPyVersion.options).some((o) => o.value === parsed.python.version);
          if (!optExists) {
            const opt = document.createElement("option");
            opt.value = parsed.python.version;
            opt.textContent = parsed.python.version;
            bPyVersion.append(opt);
          }
          bPyVersion.value = parsed.python.version;
        }
        if (bSourceBuilds) {
          bSourceBuilds.checked = Boolean(parsed.python.allow_source_builds);
        }
      }
      if (parsed.resources && typeof parsed.resources === "object") {
        if (bGpu) bGpu.checked = Boolean(parsed.resources.gpu);
        if (bMinVram && parsed.resources.min_vram_mb != null) {
          bMinVram.value = String(parsed.resources.min_vram_mb);
        }
        if (bMaxTimeout && parsed.resources.max_timeout_seconds != null) {
          bMaxTimeout.value = String(parsed.resources.max_timeout_seconds);
        }
      }
      if (Array.isArray(parsed.tools)) {
        parsedTools = parsed.tools.map((t) => ({
          name: String(t.name || ""),
          handler: String(t.handler || "state.get"),
          description: String(t.description || ""),
        }));
      }
    } catch {
      parsedTools = [];
    }
  }
  builderTools = parsedTools.length
    ? parsedTools
    : [
        { name: "get_state", handler: "state.get", description: "Read saved app state." },
        { name: "save_state", handler: "state.put", description: "Update saved app state." },
      ];
  bStatusLine.textContent = `Loaded blueprint "${bp.app_id}".`;
  renderBuilder();
}

function renderSavedBlueprints() {
  bSavedList.replaceChildren();
  if (!currentState.blueprints.length) {
    const empty = document.createElement("div");
    empty.className = "empty";
    empty.textContent = "No saved blueprints yet. Fill out the builder above and click Save Blueprint for Rocko.";
    bSavedList.append(empty);
    return;
  }
  currentState.blueprints.forEach((bp, idx) => {
    const row = document.createElement("div");
    row.className = "item";
    const main = document.createElement("div");
    main.className = "item-main";
    const title = document.createElement("div");
    title.className = "item-title";
    const badge = document.createElement("span");
    badge.className = bp.tier === 2 ? "badge tier2" : bp.tier === 1 ? "badge tier1" : "badge";
    badge.textContent = `Tier ${bp.tier}`;
    title.append(badge, document.createTextNode(` ${bp.name} (${bp.app_id})`));
    const meta = document.createElement("span");
    meta.className = "item-meta";
    const extra = bp.upstream_repo ? ` · wraps ${bp.upstream_repo}` : "";
    meta.textContent = `${bp.recipe}${extra} · ${bp.description || "Ready for Master Rocko handoff"}`;
    main.append(title, meta);

    const actions = document.createElement("div");
    actions.className = "row";

    const loadBtn = document.createElement("button");
    loadBtn.type = "button";
    loadBtn.className = "btn secondary";
    loadBtn.textContent = "Edit";
    loadBtn.addEventListener("click", () => loadBlueprintIntoEditor(bp));

    const promptBtn = document.createElement("button");
    promptBtn.type = "button";
    promptBtn.className = "btn secondary";
    promptBtn.textContent = "Copy prompt";
    promptBtn.addEventListener("click", () => copyText(buildHandoffPrompt(bp), `handoff prompt for ${bp.app_id}`));

    const rmBtn = document.createElement("button");
    rmBtn.type = "button";
    rmBtn.className = "btn secondary";
    rmBtn.textContent = "Delete";
    rmBtn.addEventListener("click", () => {
      const next = {
        ...currentState,
        blueprints: currentState.blueprints.filter((_, i) => i !== idx),
      };
      invokeTool("save_workspace_state", next);
    });

    actions.append(loadBtn, promptBtn, rmBtn);
    row.append(main, actions);
    bSavedList.append(row);
  });
}

function renderPins() {
  pinsList.replaceChildren();
  if (!currentState.pinned_apps.length) {
    const empty = document.createElement("div");
    empty.className = "empty";
    empty.textContent = "No pinned apps yet. Pin an app_id above or ask Rocko to pin one.";
    pinsList.append(empty);
    return;
  }
  for (const appId of currentState.pinned_apps) {
    const row = document.createElement("div");
    row.className = "item";
    const main = document.createElement("div");
    main.className = "item-main";
    const title = document.createElement("span");
    title.className = "item-title";
    title.textContent = appId;
    const meta = document.createElement("span");
    meta.className = "item-meta";
    meta.textContent = "Pinned for quick Canvas launch";
    main.append(title, meta);

    const rmBtn = document.createElement("button");
    rmBtn.type = "button";
    rmBtn.className = "btn secondary";
    rmBtn.textContent = "Unpin";
    rmBtn.addEventListener("click", () => {
      const next = {
        ...currentState,
        pinned_apps: currentState.pinned_apps.filter((id) => id !== appId),
      };
      invokeTool("save_workspace_state", next);
    });
    row.append(main, rmBtn);
    pinsList.append(row);
  }
}

function renderBookmarks() {
  bookmarksList.replaceChildren();
  if (!currentState.bookmarks.length) {
    const empty = document.createElement("div");
    empty.className = "empty";
    empty.textContent = "No GitHub repos tracked yet. Add a Rocko App or external repo to wrap.";
    bookmarksList.append(empty);
    return;
  }
  currentState.bookmarks.forEach((entry, idx) => {
    const row = document.createElement("div");
    row.className = "item";
    const main = document.createElement("div");
    main.className = "item-main";
    const title = document.createElement("div");
    title.className = "item-title";
    const badge = document.createElement("span");
    badge.className = entry.kind === "wrap-candidate" ? "badge wrap" : "badge";
    badge.textContent = entry.kind === "wrap-candidate" ? "Wrap" : "App";
    title.append(badge, document.createTextNode(" " + entry.repo));
    const meta = document.createElement("span");
    meta.className = "item-meta";
    meta.textContent = entry.note || "Tracked in isolated app SQLite";
    main.append(title, meta);

    const actions = document.createElement("div");
    actions.className = "row";

    if (entry.kind === "wrap-candidate") {
      const wrapBtn = document.createElement("button");
      wrapBtn.type = "button";
      wrapBtn.className = "btn secondary";
      wrapBtn.textContent = "Design wrapper";
      wrapBtn.addEventListener("click", () => {
        const repoTail = entry.repo.split("/").pop() || "wrapped-app";
        activeRecipe = "wrap-github";
        appIdManuallyEdited = false;
        bName.value = repoTail.replace(/[-_]+/g, " ").replace(/\b\w/g, (c) => c.toUpperCase()).slice(0, 80);
        bAppId.value = slugify("rocko-" + repoTail);
        bUpstream.value = entry.repo;
        bDesc.value = entry.note || `Isolated Rocko App wrapper for ${entry.repo}.`;
        setCheckedValues(bComponentsBox, []);
        bIsolate.checked = true;
        setCheckedValues(bPermsBox, ["data.read", "data.write"]);
        renderBuilder();
        switchTab("builder");
      });
      actions.append(wrapBtn);
    }

    const rmBtn = document.createElement("button");
    rmBtn.type = "button";
    rmBtn.className = "btn secondary";
    rmBtn.textContent = "Remove";
    rmBtn.addEventListener("click", () => {
      const next = {
        ...currentState,
        bookmarks: currentState.bookmarks.filter((_, i) => i !== idx),
      };
      invokeTool("save_workspace_state", next);
    });
    actions.append(rmBtn);
    row.append(main, actions);
    bookmarksList.append(row);
  });
}

function renderActivity() {
  activityList.replaceChildren();
  if (!recentActivity.length) {
    const empty = document.createElement("div");
    empty.className = "empty";
    empty.textContent = "No state changes recorded yet.";
    activityList.append(empty);
    return;
  }
  for (const item of recentActivity) {
    const row = document.createElement("div");
    row.className = "item";
    const main = document.createElement("div");
    main.className = "item-main";
    const title = document.createElement("span");
    title.className = "item-title";
    const actorLabel = (item.actor && item.actor.label) || "Host";
    title.textContent = `${actorLabel} · ${item.tool || "update"}`;
    const meta = document.createElement("span");
    meta.className = "item-meta";
    meta.textContent = `rev ${item.revision} · ${item.summary || ""}`;
    main.append(title, meta);
    row.append(main);
    activityList.append(row);
  }
}

function renderAll() {
  renderPins();
  renderBookmarks();
  renderSavedBlueprints();
  renderActivity();
  renderBuilder();
  if (document.activeElement !== noteInput) {
    noteInput.value = currentState.workspace_note;
  }
}

function switchTab(view) {
  for (const b of tabButtons) b.setAttribute("aria-selected", String(b.dataset.view === view));
  for (const p of panels) p.classList.toggle("hidden", p.dataset.panel !== view);
}

for (const btn of tabButtons) {
  btn.addEventListener("click", () => switchTab(btn.dataset.view));
}

for (const btn of recipeButtons) {
  btn.addEventListener("click", () => {
    activeRecipe = btn.dataset.recipe;
    if (activeRecipe === "creative-shared") {
      bIsolate.checked = false;
      const perms = new Set(getCheckedValues(bPermsBox));
      perms.add("component.use");
      setCheckedValues(bPermsBox, Array.from(perms));
      if (!getCheckedValues(bComponentsBox).length) {
        setCheckedValues(bComponentsBox, ["tts.core"]);
      }
    } else if (activeRecipe === "wrap-github" || activeRecipe === "custom-python") {
      if (!parseRequirements(bReqs.value).length && !getCheckedValues(bComponentsBox).length) {
        bIsolate.checked = true;
      }
      if (bIsolate.checked) {
        setCheckedValues(bComponentsBox, []);
      }
    }
    renderBuilder();
  });
}

bName.addEventListener("input", () => {
  if (!appIdManuallyEdited) {
    bAppId.value = slugify(bName.value);
  }
  renderBuilder();
});
bAppId.addEventListener("input", () => {
  appIdManuallyEdited = true;
  renderBuilder();
});
for (const el of [bVersion, bUpstream, bDesc, bPyVersion, bReqs, bIsolate, bSourceBuilds, bGpu, bMinVram, bMaxTimeout, bNotes]) {
  if (!el) continue;
  el.addEventListener("input", renderBuilder);
  el.addEventListener("change", () => {
    if (el === bIsolate && bIsolate.checked) {
      setCheckedValues(bComponentsBox, []);
    }
    if (el === bGpu && bGpu.checked) {
      const perms = new Set(getCheckedValues(bPermsBox));
      perms.add("gpu.use");
      setCheckedValues(bPermsBox, Array.from(perms));
    }
    renderBuilder();
  });
}
for (const box of [bComponentsBox, bPermsBox, bChecklistBox]) {
  box.addEventListener("change", () => {
    if (box === bComponentsBox && getCheckedValues(bComponentsBox).length) {
      bIsolate.checked = false;
      const perms = new Set(getCheckedValues(bPermsBox));
      perms.add("component.use");
      setCheckedValues(bPermsBox, Array.from(perms));
    }
    renderBuilder();
  });
}

bAddToolBtn.addEventListener("click", () => {
  const name = bToolName.value.trim().toLowerCase();
  if (!TOOL_NAME_RE.test(name)) {
    bStatusLine.textContent = "Tool name must be snake_case starting with a letter (e.g. render_track).";
    return;
  }
  if (builderTools.some((t) => t.name === name)) {
    bStatusLine.textContent = `Tool "${name}" already exists.`;
    return;
  }
  builderTools.push({
    name,
    handler: bToolHandler.value,
    description: bToolDesc.value.trim() || `Run ${name}.`,
  });
  bToolName.value = "";
  bToolDesc.value = "";
  bStatusLine.textContent = `Added tool "${name}".`;
  renderBuilder();
});

bSaveBtn.addEventListener("click", () => {
  const { issues, blueprint } = buildManifestAndCheck();
  if (issues.length) {
    bStatusLine.textContent = "Fix validation issues before saving blueprint.";
    return;
  }
  const rest = currentState.blueprints.filter((bp) => bp.app_id !== blueprint.app_id);
  invokeTool("save_workspace_state", {
    ...currentState,
    blueprints: [...rest, blueprint],
  });
});

bCopyPromptBtn.addEventListener("click", () => {
  const { blueprint } = buildManifestAndCheck();
  copyText(buildHandoffPrompt(blueprint), "handoff prompt for Master Rocko");
});

bCopyManifestBtn.addEventListener("click", () => {
  const { manifestJson } = buildManifestAndCheck();
  copyText(manifestJson, "rocko-app.json");
});

pinForm.addEventListener("submit", (e) => {
  e.preventDefault();
  const id = pinInput.value.trim().toLowerCase();
  if (!id) return;
  if (!currentState.pinned_apps.includes(id)) {
    const next = { ...currentState, pinned_apps: [...currentState.pinned_apps, id] };
    invokeTool("save_workspace_state", next);
  }
  pinInput.value = "";
});

saveNoteBtn.addEventListener("click", () => {
  invokeTool("save_workspace_state", { ...currentState, workspace_note: noteInput.value });
});

let resetArmedUntil = 0;
let resetTimer = null;
resetBtn.addEventListener("click", () => {
  const now = Date.now();
  if (now > resetArmedUntil) {
    resetArmedUntil = now + 5000;
    resetBtn.textContent = "Click again to confirm reset";
    statusEl.textContent = "Click Reset again within 5 seconds to erase all pins, bookmarks, notes, and blueprints.";
    clearTimeout(resetTimer);
    resetTimer = setTimeout(() => {
      resetArmedUntil = 0;
      resetBtn.textContent = "Reset all";
    }, 5200);
    return;
  }
  resetArmedUntil = 0;
  clearTimeout(resetTimer);
  resetBtn.textContent = "Reset all";
  invokeTool("reset_workspace_state", {});
});

bookmarkForm.addEventListener("submit", (e) => {
  e.preventDefault();
  const repo = repoInput.value.trim();
  if (!repo) return;
  const entry = {
    repo,
    kind: kindInput.value === "wrap-candidate" ? "wrap-candidate" : "rocko-app",
    note: bookmarkNoteInput.value.trim(),
  };
  invokeTool("save_workspace_state", {
    ...currentState,
    bookmarks: [...currentState.bookmarks, entry],
  });
  repoInput.value = "";
  bookmarkNoteInput.value = "";
});

window.addEventListener("message", (event) => {
  if (event.source !== window.parent) return;
  const msg = event.data;
  if (!msg || msg.protocol !== "rocko-app-bridge" || msg.version !== 1 || msg.app_id !== APP_ID) {
    return;
  }
  if (msg.type === "host.init") {
    if (typeof msg.session_nonce !== "string" || !msg.session_nonce) return;
    if (sessionNonce !== null && hostOrigin !== "*" && event.origin !== hostOrigin) return;
    sessionNonce = msg.session_nonce;
    hostOrigin =
      event.origin && event.origin !== "null"
        ? event.origin
        : typeof msg.host_origin === "string" && msg.host_origin
          ? msg.host_origin
          : "*";
    stateRevision = msg.state_revision || 1;
    currentState = normalizeState(msg.initial_state);
    recentActivity = Array.isArray(msg.recent_activity) ? msg.recent_activity : [];
    pillEl.textContent = `Connected · rev ${stateRevision}`;
    statusEl.textContent = "Ready";
    bStatusLine.textContent = "Ready";
    renderAll();
    return;
  }
  if (!sessionNonce || msg.session_nonce !== sessionNonce) return;
  if (hostOrigin !== "*" && event.origin !== hostOrigin) return;
  if (msg.type === "host.invoke.result") {
    stateRevision = msg.state_revision || stateRevision;
    const invokedTool = msg.tool || lastInvokedTool;
    const wasReset = invokedTool === "reset_workspace_state";
    lastInvokedTool = "";
    currentState = normalizeState(msg.result, { isReset: wasReset });
    if (Array.isArray(msg.recent_activity)) recentActivity = msg.recent_activity;
    const who = (msg.actor && msg.actor.label) || "You";
    pillEl.textContent = `${who} · rev ${stateRevision}`;
    if (wasReset) {
      statusEl.textContent = `Workspace state reset (rev ${stateRevision})`;
      bStatusLine.textContent = `Workspace state reset (rev ${stateRevision})`;
    } else {
      statusEl.textContent = `Saved (rev ${stateRevision})`;
      bStatusLine.textContent = `Saved workspace state (rev ${stateRevision})`;
    }
    renderAll();
  } else if (msg.type === "host.state.changed") {
    stateRevision = msg.state_revision || stateRevision;
    currentState = normalizeState(msg.state, { isReset: msg.tool === "reset_workspace_state" });
    if (Array.isArray(msg.recent_activity)) recentActivity = msg.recent_activity;
    const who = (msg.actor && msg.actor.label) || "Host";
    pillEl.textContent = `Updated by ${who} · rev ${stateRevision}`;
    statusEl.textContent = `Synced from ${who} (rev ${stateRevision})`;
    bStatusLine.textContent = `Synced from ${who} (rev ${stateRevision})`;
    renderAll();
  } else if (msg.type === "host.invoke.error") {
    statusEl.textContent = `Error: ${msg.message || msg.code}`;
    bStatusLine.textContent = `Error: ${msg.message || msg.code}`;
  }
});

renderBuilder();
window.parent.postMessage(
  { protocol: "rocko-app-bridge", version: 1, type: "app.ready", app_id: APP_ID },
  "*"
);
