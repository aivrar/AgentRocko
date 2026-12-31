const APP_ID = "rocko-app-manager";

const APP_ID_RE = /^[a-z0-9][a-z0-9-]{1,63}$/;
const TOOL_NAME_RE = /^[a-z][a-z0-9_]{0,47}$/;
const SEMVER_RE = /^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?$/;
const PINNED_REQ_RE = /^(?=.{1,160}$)[A-Za-z0-9][A-Za-z0-9._-]{0,127}==[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$/;
const REPO_SLUG_RE = /^[A-Za-z0-9_.-]{1,100}\/[A-Za-z0-9_.-]{1,100}$/;
const PLACEHOLDER_UPSTREAM_COMMIT = "0".repeat(40);

const MAX_PINNED_APPS = 64;
const MAX_PINNED_APP_LEN = 64;
const MAX_BOOKMARKS = 64;
const MAX_BOOKMARK_REPO_LEN = 200;
const MAX_BOOKMARK_NOTE_LEN = 300;
const MAX_BLUEPRINTS = 32;
const MAX_BLUEPRINT_REQS = 64;
const MAX_REQUIREMENT_LEN = 160;
const MAX_BLUEPRINT_TOOLS = 32;
const MAX_TOOL_SUMMARY_LEN = 220;
const MAX_VERSION_LEN = 32;
const MAX_UPSTREAM_REPO_LEN = 200;
const MAX_WORKSPACE_NOTE_LEN = 4000;
const MAX_POST_MESSAGE_BYTES = 262144;
const INVOKE_TIMEOUT_MS = 30000;

const CATALOG_CATEGORIES = [
  "All",
  "Creative & Media",
  "Knowledge & Docs",
  "Data & Research",
  "Dev & Ops",
  "AI & Training",
];

const OFFICIAL_APPS = [
  // Creative & Media (8)
  {
    id: "rocko-daw",
    name: "Rocko DAW",
    repo: "aivrar/rocko-daw",
    version: "0.4.4",
    tier: 2,
    category: "Creative & Media",
    isNew: false,
    summary: "Multi-track DAW with Web Audio synths, piano roll, track FX, MIDI I/O, 1-click FluidSynth, Overtone 48 kHz mastering, and ACE-Step 1.5.",
    tags: ["audio", "music", "midi", "synth", "fluidsynth", "ace-step"],
  },
  {
    id: "rocko-3d-studio",
    name: "Rocko 3D Studio",
    repo: "aivrar/rocko-3d-studio",
    version: "0.4.5",
    tier: 2,
    category: "Creative & Media",
    isNew: false,
    summary: "3D Asset Factory with PBR viewport, Ashen Engine, RaySynapse WebGPU, TRELLIS.2, TripoSR, UniRig, Hunyuan3D-2, HY-Motion, and NeRFStudio.",
    tags: ["3d", "glb", "pbr", "trellis", "ashen", "webgpu"],
  },
  {
    id: "rocko-cad-studio",
    name: "Rocko CAD Studio",
    repo: "aivrar/rocko-cad-studio",
    version: "0.3.5",
    tier: 2,
    category: "Creative & Media",
    isNew: false,
    summary: "Parametric mechanical CAD & 3D printing workbench in millimeters with printability checks, STL/OBJ export, OpenSCAD, CadQuery, and FreeCAD.",
    tags: ["cad", "stl", "3d-printing", "openscad", "cadquery", "freecad"],
  },
  {
    id: "rocko-game-studio",
    name: "Rocko Game Studio",
    repo: "aivrar/rocko-game-studio",
    version: "0.3.6",
    tier: 2,
    category: "Creative & Media",
    isNew: false,
    summary: "Co-driven 2D & 3D game workbench with portable HTML5 exports and 1-click bridges for Raea, Godot 4, RaySynapse WebGPU, and JS engine packs.",
    tags: ["game", "threejs", "godot", "phaser", "html5", "raea"],
  },
  {
    id: "rocko-motion-studio",
    name: "Rocko Motion Studio",
    repo: "aivrar/rocko-motion-studio",
    version: "0.3.7",
    tier: 2,
    category: "Creative & Media",
    isNew: false,
    summary: "Code-first 60 FPS motion graphics, explainers, and launch video studio with beat-synced timelines, Brand Kits, and VME handoff.",
    tags: ["motion", "video", "animation", "vme", "raea"],
  },
  {
    id: "rocko-talking-studio",
    name: "Rocko Talking Studio",
    repo: "aivrar/rocko-talking-studio",
    version: "0.3.4",
    tier: 2,
    category: "Creative & Media",
    isNew: false,
    summary: "Talking-head lip-sync, WAV audio pre-check, multi-shot script batch planner, and 1-click isolated MuseTalk & LivePortrait installers.",
    tags: ["lipsync", "avatar", "musetalk", "liveportrait", "wav", "tts"],
  },
  {
    id: "rocko-image-studio",
    name: "Rocko Image Studio",
    repo: "aivrar/rocko-image-studio",
    version: "0.1.1",
    tier: 2,
    category: "Creative & Media",
    isNew: true,
    summary: "Craft local image recipes, plan FLUX.2 Klein 4B batch sweeps, compile ComfyUI graphs, extract WCAG palettes, and compare frames on a light table.",
    tags: ["image", "flux2", "comfyui", "palette", "wcag", "contact-sheet"],
  },
  {
    id: "rocko-video-studio",
    name: "Rocko Video Studio",
    repo: "aivrar/rocko-video-studio",
    version: "0.1.1",
    tier: 2,
    category: "Creative & Media",
    isNew: true,
    summary: "Edit multitrack cuts, pace storyboards, build SRT subtitles, plan audio mixes, and compile Agent Rocko VME and FFmpeg render recipes.",
    tags: ["video", "nle", "storyboard", "subtitles", "ffmpeg", "vme"],
  },

  // Knowledge & Docs (3)
  {
    id: "rocko-deck-studio",
    name: "Rocko Deck Studio",
    repo: "aivrar/rocko-deck-studio",
    version: "0.1.1",
    tier: 2,
    category: "Knowledge & Docs",
    isNew: true,
    summary: "Editorial slide deck & pitch authoring studio with Swiss typography, deterministic SVG chart embedding, readability audits, and HTML5 presenter export.",
    tags: ["slides", "deck", "pitch", "presentation", "svg", "html5"],
  },
  {
    id: "rocko-web-studio",
    name: "Rocko Web Studio",
    repo: "aivrar/rocko-web-studio",
    version: "0.1.1",
    tier: 2,
    category: "Knowledge & Docs",
    isNew: true,
    summary: "Visual static site, section library, design-token, SEO & WCAG 2.2 accessibility workbench with zero-dependency multi-page HTML/CSS/sitemap export.",
    tags: ["web", "html", "css", "seo", "wcag", "static-site"],
  },
  {
    id: "rocko-board-studio",
    name: "Rocko Board Studio",
    repo: "aivrar/rocko-board-studio",
    version: "0.1.1",
    tier: 2,
    category: "Knowledge & Docs",
    isNew: true,
    summary: "Infinite architecture whiteboard, flowchart, and mindmap studio with layered auto-layout, bidirectional Mermaid import/export, and standalone SVG export.",
    tags: ["whiteboard", "diagram", "mermaid", "flowchart", "mindmap", "svg"],
  },

  // Data & Research (2)
  {
    id: "rocko-research-studio",
    name: "Rocko Research Studio",
    repo: "aivrar/rocko-research-studio",
    version: "0.1.1",
    tier: 2,
    category: "Data & Research",
    isNew: true,
    summary: "Local knowledge vault, FTS5 note graph, evidence-backed claim tracker, comparison matrix builder, BibTeX generator, and research dossier exporter.",
    tags: ["research", "notes", "fts5", "bibtex", "citations", "dossier"],
  },
  {
    id: "rocko-data-studio",
    name: "Rocko Data Studio",
    repo: "aivrar/rocko-data-studio",
    version: "0.1.1",
    tier: 2,
    category: "Data & Research",
    isNew: true,
    summary: "Profile local CSV and JSON datasets in SQLite, run safe read-only SQL queries, detect numeric anomalies, and chart results in crisp SVG.",
    tags: ["data", "csv", "json", "sqlite", "sql", "charts", "anomalies"],
  },

  // Dev & Ops (6)
  {
    id: "rocko-app-manager",
    name: "Rocko App Manager",
    repo: "aivrar/rocko-app-manager",
    version: "1.3.1",
    tier: 0,
    category: "Dev & Ops",
    isNew: false,
    summary: "Official Tier 0 workspace hub, 22-App MIT Ecosystem Catalog, GitHub wrap queue, and visual rocko-app.json App Builder.",
    tags: ["hub", "builder", "manifest", "catalog", "tier0"],
  },
  {
    id: "rocko-code-ide",
    name: "Rocko Code IDE",
    repo: "aivrar/rocko-code-ide",
    version: "0.1.6",
    tier: 2,
    category: "Dev & Ops",
    isNew: false,
    summary: "VS Code-inspired co-driven codebase workspace with live diffs, SHA-256 locking, local Git, diagnostics, bounded runner, and Stage 2 OpenVSCode status.",
    tags: ["code", "ide", "git", "diff", "openvscode"],
  },
  {
    id: "rocko-torrent",
    name: "Rocko Torrent",
    repo: "aivrar/rocko-torrent",
    version: "0.1.7",
    tier: 2,
    category: "Dev & Ops",
    isNew: false,
    summary: "BitTorrent & open-weight AI model downloader with catalog search, magnets, optional seeding, SHA-256 verification, and static GGUF safety checks.",
    tags: ["torrent", "models", "gguf", "weights", "download"],
  },
  {
    id: "rocko-flow-studio",
    name: "Rocko Flow Studio",
    repo: "aivrar/rocko-flow-studio",
    version: "0.1.1",
    tier: 2,
    category: "Dev & Ops",
    isNew: true,
    summary: "Design DAG workflows and operational runbooks, validate cycles and dependencies, dry-run step graphs, and compile Agent Rocko workflows.",
    tags: ["workflow", "dag", "runbook", "orchestration", "automation"],
  },
  {
    id: "rocko-command-center",
    name: "Rocko Command Center",
    repo: "aivrar/rocko-command-center",
    version: "0.1.1",
    tier: 2,
    category: "Dev & Ops",
    isNew: true,
    summary: "Keyboard-first daily operations HQ: projects, Kanban boards, sprints, OKRs, focus timeboxes, dependency audits, and standup digests.",
    tags: ["kanban", "sprints", "okr", "tasks", "ops", "standup"],
  },
  {
    id: "rocko-api-studio",
    name: "Rocko API Studio",
    repo: "aivrar/rocko-api-studio",
    version: "0.1.1",
    tier: 2,
    category: "Dev & Ops",
    isNew: true,
    summary: "Inspect OpenAPI contracts, send local HTTP requests, run response assertions, and convert curl commands with secret-safe environments.",
    tags: ["api", "openapi", "http", "rest", "curl", "testing"],
  },

  // AI & Training (3)
  {
    id: "rocko-lora-studio",
    name: "Rocko LoRA Studio",
    repo: "aivrar/rocko-lora-studio",
    version: "0.3.1",
    tier: 2,
    category: "AI & Training",
    isNew: false,
    summary: "Dataset preparation, captioning, and 1-click ostris/ai-toolkit LoRA training for FLUX.2, Wan 2.2, Qwen-Image, LTX-Video, HunyuanVideo, Z-Image & SDXL.",
    tags: ["lora", "flux2", "wan22", "sdxl", "ai-toolkit", "training"],
  },
  {
    id: "rocko-train-studio",
    name: "Rocko Train Studio",
    repo: "aivrar/rocko-train-studio",
    version: "0.2.6",
    tier: 2,
    category: "AI & Training",
    isNew: false,
    summary: "Full-spectrum local model & adapter trainer for LLM QLoRA, VLM, ACE-Step music, Kokoro voice, Whisper, diffusion, and embeddings.",
    tags: ["training", "llm", "qlora", "vlm", "whisper", "kokoro"],
  },
  {
    id: "rocko-model-arena",
    name: "Rocko Model Arena",
    repo: "aivrar/rocko-model-arena",
    version: "0.2.1",
    tier: 2,
    category: "AI & Training",
    isNew: false,
    summary: "Zero-dependency blind side-by-side AI evaluation lab with shuffled cards, unique-word diff highlights, local Elo leaderboard, and Markdown/JSON scorecards.",
    tags: ["eval", "arena", "elo", "benchmark", "blind-test"],
  },
];

const OFFICIAL_OPS_SKILLS_PACK = {
  repo: "aivrar/rocko-ops-efficiency-skills",
  name: "Rocko Operational Efficiency Skills",
  note: "Official MIT operational efficiency skill pack (6 skills for Agent Rocko v0.1.70+): concurrency, model routing, zero-bloat apps, GPU VRAM hygiene, off-C: recovery & QA.",
};

let sessionNonce = null;
let hostOrigin = "*";
let stateRevision = 1;
const inFlightInvokes = new Map();
const mutationQueue = [];
let activeRequestId = null;
let activeRequestTimer = null;
let requestSeq = 0;
let currentState = {
  pinned_apps: ["rocko-app-manager"],
  bookmarks: [],
  blueprints: [],
  workspace_note: "",
};
let recentActivity = [];

let activeCategory = "All";
let catalogQuery = "";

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

const catalogSearch = document.getElementById("catalog-search");
const catalogClearBtn = document.getElementById("catalog-clear-btn");
const catalogCategoriesEl = document.getElementById("catalog-categories");
const catalogGrid = document.getElementById("catalog-grid");
const catalogCountPill = document.getElementById("catalog-count-pill");
const catalogStatusLine = document.getElementById("catalog-status-line");
const copyOpsSkillsBtn = document.getElementById("btn-copy-ops-skills");
const bookmarkOpsSkillsBtn = document.getElementById("btn-bookmark-ops-skills");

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
const bResourcesWrap = document.getElementById("b-resources-wrap");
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

function nextRequestId() {
  requestSeq += 1;
  return `req-${Date.now()}-${requestSeq}-${Math.random().toString(16).slice(2, 8)}`;
}

function setAllStatuses(text) {
  if (statusEl) statusEl.textContent = text;
  if (bStatusLine) bStatusLine.textContent = text;
  if (catalogStatusLine) catalogStatusLine.textContent = text;
}

function utf8ByteLength(str) {
  if (typeof TextEncoder === "function") {
    return new TextEncoder().encode(str).length;
  }
  let bytes = 0;
  for (let i = 0; i < str.length; i += 1) {
    const code = str.charCodeAt(i);
    if (code <= 0x7f) {
      bytes += 1;
    } else if (code <= 0x7ff) {
      bytes += 2;
    } else if (code >= 0xd800 && code <= 0xdbff && i + 1 < str.length) {
      bytes += 4;
      i += 1;
    } else {
      bytes += 3;
    }
  }
  return bytes;
}

function clearActiveRequestTimer() {
  if (activeRequestTimer !== null) {
    clearTimeout(activeRequestTimer);
    activeRequestTimer = null;
  }
}

function drainMutationQueue() {
  if (!sessionNonce || activeRequestId !== null) return;
  while (mutationQueue.length > 0 && activeRequestId === null) {
    const job = mutationQueue.shift();
    const args = typeof job.argsOrBuilder === "function" ? job.argsOrBuilder(currentState) : job.argsOrBuilder;
    if (args === null || args === undefined) {
      continue;
    }
    const requestId = nextRequestId();
    const payload = {
      protocol: "rocko-app-bridge",
      version: 1,
      type: "app.invoke",
      app_id: APP_ID,
      session_nonce: sessionNonce,
      request_id: requestId,
      tool: job.tool,
      arguments: args,
      expected_revision: stateRevision,
    };
    let serialized = "";
    try {
      serialized = JSON.stringify(payload);
    } catch (err) {
      setAllStatuses(`Error: ${(err && err.message) || "Could not serialize message for Rocko host."}`);
      continue;
    }
    const payloadBytes = utf8ByteLength(serialized);
    if (payloadBytes > MAX_POST_MESSAGE_BYTES) {
      setAllStatuses(
        `Error: Outgoing payload (${payloadBytes} bytes) exceeds the 256 KiB (${MAX_POST_MESSAGE_BYTES} bytes) Rocko bridge limit. Remove or shorten saved items before retrying.`
      );
      continue;
    }
    inFlightInvokes.set(requestId, job.tool);
    activeRequestId = requestId;
    const pendingText = job.tool === "reset_workspace_state" ? "Resetting..." : "Saving...";
    setAllStatuses(pendingText);
    try {
      window.parent.postMessage(payload, hostOrigin);
    } catch (err) {
      inFlightInvokes.delete(requestId);
      activeRequestId = null;
      clearActiveRequestTimer();
      setAllStatuses(`Error: ${(err && err.message) || "Could not post message to Rocko host."}`);
      continue;
    }
    clearActiveRequestTimer();
    activeRequestTimer = setTimeout(() => {
      if (activeRequestId !== requestId) return;
      activeRequestTimer = null;
      inFlightInvokes.delete(requestId);
      activeRequestId = null;
      setAllStatuses("Error: Timed out waiting for Rocko host reply. Please retry.");
      drainMutationQueue();
    }, INVOKE_TIMEOUT_MS);
    if (activeRequestTimer && typeof activeRequestTimer.unref === "function") {
      activeRequestTimer.unref();
    }
    break;
  }
}

function invokeTool(tool, argsOrBuilder) {
  if (!sessionNonce) {
    setAllStatuses("Waiting for Rocko bridge...");
    return false;
  }
  mutationQueue.push({ tool, argsOrBuilder });
  if (activeRequestId === null) {
    drainMutationQueue();
  } else {
    setAllStatuses(tool === "reset_workspace_state" ? "Resetting..." : "Saving...");
  }
  return true;
}

function formatToolSummary(tool) {
  const desc = tool.description || `Run ${tool.name}.`;
  return `${tool.name} (${tool.handler}): ${desc}`;
}

function resetHiddenResourceControls() {
  if (bGpu) bGpu.checked = false;
  if (bMinVram) bMinVram.value = "0";
  if (bMaxTimeout) bMaxTimeout.value = "3600";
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

function githubSlug(repo) {
  return repo.trim()
    .replace(/^https?:\/\/(?:www\.)?github\.com\//i, "")
    .replace(/\/$/, "")
    .replace(/\.git$/i, "");
}

function normalizeRepoKey(repo) {
  return githubSlug(repo).toLowerCase();
}

function validUpstream(repo) {
  return typeof repo === "string" && repo.length <= MAX_UPSTREAM_REPO_LEN &&
    REPO_SLUG_RE.test(repo) && !repo.includes("./") &&
    !repo.endsWith(".") && !repo.toLowerCase().endsWith(".git");
}

function isRepoBookmarked(repo) {
  const key = normalizeRepoKey(repo);
  return currentState.bookmarks.some((b) => normalizeRepoKey(b.repo) === key);
}

function buildInstallPrompt(app) {
  return [
    `Install the official MIT Rocko App "${app.name}" (${app.id}, v${app.version}) from https://github.com/${app.repo}.`,
    `Verify its rocko-app.json manifest, keep all storage off C:, and open it in Canvas once installed.`,
  ].join("\n");
}

function buildOpsSkillsPrompt() {
  return [
    `Import the official MIT operational efficiency skills pack from https://github.com/${OFFICIAL_OPS_SKILLS_PACK.repo} as inert Agent Skill packages.`,
    `Keep all downloads and caches off C:, run Value Check on all 6 skills under skills/<skill-id>/SKILL.md, and report readiness.`,
  ].join("\n");
}

function bookmarkRepoFromCatalog(repo, note, label) {
  const cleanRepo = String(repo || "").trim().slice(0, MAX_BOOKMARK_REPO_LEN);
  const cleanNote = String(note || "").trim().slice(0, MAX_BOOKMARK_NOTE_LEN);
  if (isRepoBookmarked(cleanRepo)) {
    if (catalogStatusLine) catalogStatusLine.textContent = `${label} is already in your GitHub bookmarks.`;
    return;
  }
  if (currentState.bookmarks.length >= MAX_BOOKMARKS) {
    if (catalogStatusLine) catalogStatusLine.textContent = `Maximum ${MAX_BOOKMARKS} bookmarks reached. Remove a bookmark first.`;
    return;
  }
  invokeTool("save_workspace_state", (state) => {
    const exists = state.bookmarks.some((b) => normalizeRepoKey(b.repo) === normalizeRepoKey(cleanRepo));
    if (exists) return null;
    if (state.bookmarks.length >= MAX_BOOKMARKS) {
      if (catalogStatusLine) catalogStatusLine.textContent = `Maximum ${MAX_BOOKMARKS} bookmarks reached. Remove a bookmark first.`;
      return null;
    }
    return {
      ...state,
      bookmarks: [...state.bookmarks, { repo: cleanRepo, kind: "rocko-app", note: cleanNote }],
    };
  });
}

function pinAppFromCatalog(appId) {
  const cleanId = String(appId || "").trim().toLowerCase().slice(0, MAX_PINNED_APP_LEN);
  if (currentState.pinned_apps.includes(cleanId)) {
    if (catalogStatusLine) catalogStatusLine.textContent = `${cleanId} is already pinned.`;
    return;
  }
  if (currentState.pinned_apps.length >= MAX_PINNED_APPS) {
    if (catalogStatusLine) catalogStatusLine.textContent = `Maximum ${MAX_PINNED_APPS} pinned apps reached. Unpin an app first.`;
    return;
  }
  invokeTool("save_workspace_state", (state) => {
    if (state.pinned_apps.includes(cleanId)) return null;
    if (state.pinned_apps.length >= MAX_PINNED_APPS) {
      if (catalogStatusLine) catalogStatusLine.textContent = `Maximum ${MAX_PINNED_APPS} pinned apps reached. Unpin an app first.`;
      return null;
    }
    return { ...state, pinned_apps: [...state.pinned_apps, cleanId] };
  });
}

function filterOfficialApps() {
  const q = catalogQuery.trim().toLowerCase();
  return OFFICIAL_APPS.filter((app) => {
    if (activeCategory !== "All" && app.category !== activeCategory) return false;
    if (!q) return true;
    const hay = `${app.id} ${app.name} ${app.repo} ${app.category} ${app.summary} ${app.tags.join(" ")}`.toLowerCase();
    return hay.includes(q);
  });
}

function renderCatalogCategories() {
  if (!catalogCategoriesEl) return;
  catalogCategoriesEl.replaceChildren();
  for (const cat of CATALOG_CATEGORIES) {
    const count = cat === "All"
      ? OFFICIAL_APPS.length
      : OFFICIAL_APPS.filter((a) => a.category === cat).length;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "cat-pill";
    btn.setAttribute("aria-pressed", String(cat === activeCategory));
    btn.textContent = `${cat} (${count})`;
    btn.addEventListener("click", () => {
      activeCategory = cat;
      renderCatalog();
    });
    catalogCategoriesEl.append(btn);
  }
}

function renderCatalog() {
  renderCatalogCategories();
  if (!catalogGrid) return;
  const filtered = filterOfficialApps();
  if (catalogCountPill) {
    catalogCountPill.textContent = `${filtered.length} of ${OFFICIAL_APPS.length} apps`;
  }
  if (bookmarkOpsSkillsBtn) {
    const booked = isRepoBookmarked(OFFICIAL_OPS_SKILLS_PACK.repo);
    bookmarkOpsSkillsBtn.textContent = booked ? "Bookmarked Skills Repo" : "Bookmark Skills Repo";
    bookmarkOpsSkillsBtn.disabled = booked;
  }

  catalogGrid.replaceChildren();
  if (!filtered.length) {
    const empty = document.createElement("div");
    empty.className = "empty";
    empty.textContent = "No official apps match your filter. Clear search or pick All categories.";
    catalogGrid.append(empty);
    return;
  }

  for (const app of filtered) {
    const card = document.createElement("article");
    card.className = "catalog-card";

    const head = document.createElement("div");
    head.className = "catalog-card-head";

    const titleRow = document.createElement("div");
    titleRow.className = "catalog-card-title";
    const nameEl = document.createElement("span");
    nameEl.textContent = app.name;
    const verBadge = document.createElement("span");
    verBadge.className = "badge";
    verBadge.textContent = `v${app.version}`;
    titleRow.append(nameEl, verBadge);

    const repoEl = document.createElement("div");
    repoEl.className = "catalog-repo";
    repoEl.textContent = app.repo;

    const badges = document.createElement("div");
    badges.className = "catalog-badges";
    const tierBadge = document.createElement("span");
    tierBadge.className = app.tier === 2 ? "badge tier2" : app.tier === 1 ? "badge tier1" : "badge";
    tierBadge.textContent = `Tier ${app.tier}`;
    const catBadge = document.createElement("span");
    catBadge.className = "badge cat";
    catBadge.textContent = app.category;
    badges.append(tierBadge, catBadge);
    if (app.isNew) {
      const newBadge = document.createElement("span");
      newBadge.className = "badge new-tag";
      newBadge.textContent = "New";
      badges.append(newBadge);
    }

    const desc = document.createElement("p");
    desc.className = "catalog-desc";
    desc.textContent = app.summary;

    head.append(titleRow, repoEl, badges, desc);

    const actions = document.createElement("div");
    actions.className = "catalog-actions";

    const copyBtn = document.createElement("button");
    copyBtn.type = "button";
    copyBtn.className = "btn sm";
    copyBtn.textContent = "Copy Install Prompt";
    copyBtn.addEventListener("click", () => {
      copyText(buildInstallPrompt(app), `install prompt for ${app.id}`, catalogStatusLine);
    });

    const bookmarked = isRepoBookmarked(app.repo);
    const bmBtn = document.createElement("button");
    bmBtn.type = "button";
    bmBtn.className = "btn secondary sm";
    bmBtn.textContent = bookmarked ? "Bookmarked" : "Bookmark Repo";
    bmBtn.disabled = bookmarked;
    bmBtn.addEventListener("click", () => {
      bookmarkRepoFromCatalog(app.repo, app.summary, app.name);
    });

    const pinned = currentState.pinned_apps.includes(app.id);
    const pinBtn = document.createElement("button");
    pinBtn.type = "button";
    pinBtn.className = "btn secondary sm";
    pinBtn.textContent = pinned ? "Pinned" : "Pin";
    pinBtn.disabled = pinned;
    pinBtn.addEventListener("click", () => {
      pinAppFromCatalog(app.id);
    });

    actions.append(copyBtn, bmBtn, pinBtn);
    card.append(head, actions);
    catalogGrid.append(card);
  }
}

function buildManifestAndCheck() {
  const tier = recipeTier(activeRecipe);
  const appId = bAppId.value.trim().toLowerCase();
  const name = bName.value.trim() || "My Rocko App";
  const version = bVersion.value.trim() || "0.1.0";
  const description = bDesc.value.trim();
  const upstream = activeRecipe === "wrap-github" ? bUpstream.value.trim() : "";
  const components = tier >= 1 ? getCheckedValues(bComponentsBox) : [];
  const pyVersion = tier === 2 && bPyVersion ? bPyVersion.value : "3.14.7";
  const allowSourceBuilds = tier === 2 && bSourceBuilds ? Boolean(bSourceBuilds.checked) : false;
  const usesGpu = tier >= 1 && bGpu ? Boolean(bGpu.checked) : false;
  const minVramMb = usesGpu && bMinVram ? Math.max(0, Math.min(262144, parseInt(bMinVram.value || "0", 10) || 0)) : 0;
  const maxTimeoutS = tier >= 1 && bMaxTimeout ? Math.max(60, Math.min(86400, parseInt(bMaxTimeout.value || "3600", 10) || 3600)) : 3600;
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
  if (version.length > MAX_VERSION_LEN || !SEMVER_RE.test(version)) {
    issues.push(`Version must be valid semver of at most ${MAX_VERSION_LEN} characters (e.g. 0.1.0).`);
  }
  if (description.length > 500) {
    issues.push("Description must be at most 500 characters.");
  }
  const upstreamValid = validUpstream(upstream);
  if (activeRecipe === "wrap-github" && !upstreamValid) {
    issues.push("Enter a valid upstream GitHub repo as owner/repo (without .git, max 200 chars) when using the Wrap External GitHub Repo recipe.");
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
  if (reqs.length > MAX_BLUEPRINT_REQS) {
    issues.push(`Declare at most ${MAX_BLUEPRINT_REQS} Python requirements in a blueprint.`);
  }
  for (const req of reqs) {
    if (req.length > MAX_REQUIREMENT_LEN) {
      issues.push(`Requirement "${req.slice(0, 40)}..." exceeds ${MAX_REQUIREMENT_LEN} characters (${req.length}).`);
    } else if (!PINNED_REQ_RE.test(req)) {
      issues.push(`Requirement "${req}" must be exact-pinned as package==version.`);
    }
  }
  if (!builderTools.length) {
    issues.push("Add at least one tool so Rocko and Canvas can co-drive this app.");
  }
  if (builderTools.length > MAX_BLUEPRINT_TOOLS) {
    issues.push(`Define at most ${MAX_BLUEPRINT_TOOLS} tools in a blueprint.`);
  }
  const notesText = bNotes.value.trim();
  if (notesText.length > 2000) {
    issues.push("Build instructions must be at most 2,000 characters.");
  }
  const toolsSummary = [];
  for (const t of builderTools) {
    if (!TOOL_NAME_RE.test(t.name)) {
      issues.push(`Tool "${t.name}" must be snake_case starting with a letter (max 48 characters).`);
    }
    if (t.handler === "python" && tier === 0) {
      issues.push(`Tool "${t.name}" uses python handler — switch to a Tier 1 or Tier 2 recipe.`);
    }
    if (t.handler === "state.get" && !perms.includes("data.read")) {
      issues.push(`Tool "${t.name}" (state.get) requires the data.read permission.`);
    }
    if ((t.handler === "state.put" || t.handler === "state.delete") && !perms.includes("data.write")) {
      issues.push(`Tool "${t.name}" (${t.handler}) requires the data.write permission.`);
    }
    const summary = formatToolSummary(t);
    if (summary.length > MAX_TOOL_SUMMARY_LEN) {
      issues.push(
        `Tool "${t.name}" summary exceeds ${MAX_TOOL_SUMMARY_LEN} characters (${summary.length}). Shorten its name or description.`
      );
    }
    toolsSummary.push(summary);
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
      tools_summary: toolsSummary,
      notes: notesText,
      manifest_json: manifestJson,
      checklist_done: checklistDone,
    },
  };
}

function copyHandoffPrompt(bp) {
  if (!APP_ID_RE.test(bp.app_id) ||
      ((bp.recipe === "wrap-github" || bp.upstream_repo) && !validUpstream(bp.upstream_repo))) {
    bStatusLine.textContent = "Fix the app ID or upstream repository before copying the handoff prompt.";
    return;
  }
  copyText(buildHandoffPrompt(bp), "handoff prompt for " + bp.app_id);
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

async function copyText(text, label, targetStatus = bStatusLine) {
  const outEl = targetStatus || bStatusLine;
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      outEl.textContent = `Copied ${label} to clipboard.`;
      return;
    }
  } catch {
    // Canvas can deny clipboard access even when the API is present.
  }
  outEl.textContent = `Clipboard unavailable. Copy manually below.\n${text}`;
}

function syncRecipeVisibility() {
  const tier = recipeTier(activeRecipe);
  for (const btn of recipeButtons) {
    btn.setAttribute("aria-pressed", String(btn.dataset.recipe === activeRecipe));
  }
  bUpstreamWrap.classList.toggle("hidden", activeRecipe !== "wrap-github");
  bComponentsWrap.classList.toggle("hidden", tier === 0);
  bPythonWrap.classList.toggle("hidden", tier !== 2);
  if (bResourcesWrap) {
    bResourcesWrap.classList.toggle("hidden", tier === 0);
  }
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
  currentState.blueprints.forEach((bp) => {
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
    promptBtn.addEventListener("click", () => copyHandoffPrompt(bp));

    const rmBtn = document.createElement("button");
    rmBtn.type = "button";
    rmBtn.className = "btn secondary";
    rmBtn.textContent = "Delete";
    rmBtn.addEventListener("click", () => {
      invokeTool("save_workspace_state", (state) => ({
        ...state,
        blueprints: state.blueprints.filter((item) => item.app_id !== bp.app_id),
      }));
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
      invokeTool("save_workspace_state", (state) => ({
        ...state,
        pinned_apps: state.pinned_apps.filter((id) => id !== appId),
      }));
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
  currentState.bookmarks.forEach((entry) => {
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
        const slug = githubSlug(entry.repo);
        const repoTail = slug.split("/").pop() || "wrapped-app";
        activeRecipe = "wrap-github";
        appIdManuallyEdited = false;
        bName.value = repoTail.replace(/[-_]+/g, " ").replace(/\b\w/g, (c) => c.toUpperCase()).slice(0, 80);
        bAppId.value = slugify("rocko-" + repoTail);
        bUpstream.value = slug;
        bDesc.value = entry.note || `Isolated Rocko App wrapper for ${entry.repo}.`;
        setCheckedValues(bComponentsBox, []);
        bIsolate.checked = true;
        if (bSourceBuilds) bSourceBuilds.checked = false;
        resetHiddenResourceControls();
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
      invokeTool("save_workspace_state", (state) => {
        let removed = false;
        const bookmarks = state.bookmarks.filter((item) => {
          if (
            !removed &&
            item.repo === entry.repo &&
            item.kind === entry.kind &&
            (item.note || "") === (entry.note || "")
          ) {
            removed = true;
            return false;
          }
          return true;
        });
        return { ...state, bookmarks };
      });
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
    if (!item || typeof item !== "object") continue;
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
  renderCatalog();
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

if (catalogSearch) {
  catalogSearch.addEventListener("input", () => {
    catalogQuery = catalogSearch.value || "";
    renderCatalog();
  });
}
if (catalogClearBtn) {
  catalogClearBtn.addEventListener("click", () => {
    catalogQuery = "";
    activeCategory = "All";
    if (catalogSearch) catalogSearch.value = "";
    renderCatalog();
  });
}
if (copyOpsSkillsBtn) {
  copyOpsSkillsBtn.addEventListener("click", () => {
    copyText(buildOpsSkillsPrompt(), "skills pack import prompt", catalogStatusLine);
  });
}
if (bookmarkOpsSkillsBtn) {
  bookmarkOpsSkillsBtn.addEventListener("click", () => {
    bookmarkRepoFromCatalog(
      OFFICIAL_OPS_SKILLS_PACK.repo,
      OFFICIAL_OPS_SKILLS_PACK.note,
      OFFICIAL_OPS_SKILLS_PACK.name
    );
  });
}

for (const btn of recipeButtons) {
  btn.addEventListener("click", () => {
    activeRecipe = btn.dataset.recipe;
    if (activeRecipe === "blank-ui") {
      bIsolate.checked = false;
      if (bSourceBuilds) bSourceBuilds.checked = false;
      setCheckedValues(bComponentsBox, []);
      const perms = new Set(getCheckedValues(bPermsBox));
      perms.delete("component.use");
      setCheckedValues(bPermsBox, Array.from(perms));
      resetHiddenResourceControls();
    } else if (activeRecipe === "creative-shared") {
      bIsolate.checked = false;
      if (bSourceBuilds) bSourceBuilds.checked = false;
      const perms = new Set(getCheckedValues(bPermsBox));
      perms.add("component.use");
      setCheckedValues(bPermsBox, Array.from(perms));
      if (!getCheckedValues(bComponentsBox).length) {
        setCheckedValues(bComponentsBox, ["tts.core"]);
      }
    } else if (activeRecipe === "wrap-github" || activeRecipe === "custom-python") {
      setCheckedValues(bComponentsBox, []);
      const perms = new Set(getCheckedValues(bPermsBox));
      perms.delete("component.use");
      setCheckedValues(bPermsBox, Array.from(perms));
      if (!parseRequirements(bReqs.value).length) {
        bIsolate.checked = true;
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
  const newTool = {
    name,
    handler: bToolHandler.value,
    description: bToolDesc.value.trim() || `Run ${name}.`,
  };
  builderTools.push(newTool);
  bToolName.value = "";
  bToolDesc.value = "";
  const summaryLen = formatToolSummary(newTool).length;
  bStatusLine.textContent =
    summaryLen > MAX_TOOL_SUMMARY_LEN
      ? `Added tool "${name}" (summary is ${summaryLen} chars; max ${MAX_TOOL_SUMMARY_LEN}).`
      : `Added tool "${name}".`;
  renderBuilder();
});

bSaveBtn.addEventListener("click", () => {
  const { issues, blueprint } = buildManifestAndCheck();
  if (issues.length) {
    bStatusLine.textContent = "Fix validation issues before saving blueprint.";
    return;
  }
  const currentRest = currentState.blueprints.filter((bp) => bp.app_id !== blueprint.app_id);
  if (currentRest.length >= MAX_BLUEPRINTS) {
    bStatusLine.textContent = `Maximum ${MAX_BLUEPRINTS} saved blueprints reached. Delete or overwrite an existing blueprint first.`;
    return;
  }
  invokeTool("save_workspace_state", (state) => {
    const rest = state.blueprints.filter((bp) => bp.app_id !== blueprint.app_id);
    if (rest.length >= MAX_BLUEPRINTS) {
      bStatusLine.textContent = `Maximum ${MAX_BLUEPRINTS} saved blueprints reached. Delete or overwrite an existing blueprint first.`;
      return null;
    }
    return {
      ...state,
      blueprints: [...rest, blueprint],
    };
  });
});

bCopyPromptBtn.addEventListener("click", () => {
  const { blueprint } = buildManifestAndCheck();
  copyHandoffPrompt(blueprint);
});

bCopyManifestBtn.addEventListener("click", () => {
  const { manifestJson } = buildManifestAndCheck();
  copyText(manifestJson, "rocko-app.json");
});

pinForm.addEventListener("submit", (e) => {
  e.preventDefault();
  const id = pinInput.value.trim().toLowerCase();
  if (!id) return;
  if (id.length > MAX_PINNED_APP_LEN) {
    statusEl.textContent = `App ID must be at most ${MAX_PINNED_APP_LEN} characters.`;
    return;
  }
  if (currentState.pinned_apps.includes(id)) {
    pinInput.value = "";
    return;
  }
  if (currentState.pinned_apps.length >= MAX_PINNED_APPS) {
    statusEl.textContent = `Maximum ${MAX_PINNED_APPS} pinned apps reached. Unpin an app first.`;
    return;
  }
  const queued = invokeTool("save_workspace_state", (state) => {
    if (state.pinned_apps.includes(id)) return null;
    if (state.pinned_apps.length >= MAX_PINNED_APPS) {
      statusEl.textContent = `Maximum ${MAX_PINNED_APPS} pinned apps reached. Unpin an app first.`;
      return null;
    }
    return { ...state, pinned_apps: [...state.pinned_apps, id] };
  });
  if (queued) {
    pinInput.value = "";
  }
});

saveNoteBtn.addEventListener("click", () => {
  const note = noteInput.value;
  if (note.length > MAX_WORKSPACE_NOTE_LEN) {
    statusEl.textContent = `Workspace note must be at most ${MAX_WORKSPACE_NOTE_LEN} characters.`;
    return;
  }
  invokeTool("save_workspace_state", (state) => ({ ...state, workspace_note: note }));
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
  const note = bookmarkNoteInput.value.trim();
  if (!repo) return;
  if (repo.length > MAX_BOOKMARK_REPO_LEN) {
    statusEl.textContent = `Repository must be at most ${MAX_BOOKMARK_REPO_LEN} characters.`;
    return;
  }
  if (note.length > MAX_BOOKMARK_NOTE_LEN) {
    statusEl.textContent = `Bookmark note must be at most ${MAX_BOOKMARK_NOTE_LEN} characters.`;
    return;
  }
  if (currentState.bookmarks.length >= MAX_BOOKMARKS) {
    statusEl.textContent = `Maximum ${MAX_BOOKMARKS} bookmarks reached. Remove a bookmark first.`;
    return;
  }
  const entry = {
    repo,
    kind: kindInput.value === "wrap-candidate" ? "wrap-candidate" : "rocko-app",
    note,
  };
  const queued = invokeTool("save_workspace_state", (state) => {
    if (state.bookmarks.length >= MAX_BOOKMARKS) {
      statusEl.textContent = `Maximum ${MAX_BOOKMARKS} bookmarks reached. Remove a bookmark first.`;
      return null;
    }
    return {
      ...state,
      bookmarks: [...state.bookmarks, entry],
    };
  });
  if (queued) {
    repoInput.value = "";
    bookmarkNoteInput.value = "";
  }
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
    inFlightInvokes.clear();
    mutationQueue.length = 0;
    activeRequestId = null;
    clearActiveRequestTimer();
    stateRevision = msg.state_revision || 1;
    currentState = normalizeState(msg.initial_state);
    recentActivity = Array.isArray(msg.recent_activity) ? msg.recent_activity : [];
    pillEl.textContent = `Connected · rev ${stateRevision}`;
    setAllStatuses("Ready");
    renderAll();
    return;
  }
  if (!sessionNonce || msg.session_nonce !== sessionNonce) return;
  if (hostOrigin !== "*" && event.origin !== hostOrigin) return;
  if (msg.type === "host.invoke.result") {
    const requestId = typeof msg.request_id === "string" ? msg.request_id : "";
    if (!requestId || !inFlightInvokes.has(requestId)) return;
    const invokedTool = inFlightInvokes.get(requestId) || msg.tool || "";
    inFlightInvokes.delete(requestId);
    if (activeRequestId === requestId) {
      activeRequestId = null;
      clearActiveRequestTimer();
    }
    stateRevision = msg.state_revision || stateRevision;
    const wasReset = invokedTool === "reset_workspace_state";
    currentState = normalizeState(msg.result, { isReset: wasReset });
    if (Array.isArray(msg.recent_activity)) recentActivity = msg.recent_activity;
    const who = (msg.actor && msg.actor.label) || "You";
    pillEl.textContent = `${who} · rev ${stateRevision}`;
    if (wasReset) {
      setAllStatuses(`Workspace state reset (rev ${stateRevision})`);
    } else {
      statusEl.textContent = `Saved (rev ${stateRevision})`;
      bStatusLine.textContent = `Saved workspace state (rev ${stateRevision})`;
      if (catalogStatusLine) catalogStatusLine.textContent = `Saved (rev ${stateRevision})`;
    }
    renderAll();
    drainMutationQueue();
  } else if (msg.type === "host.state.changed") {
    stateRevision = msg.state_revision || stateRevision;
    currentState = normalizeState(msg.state, { isReset: msg.tool === "reset_workspace_state" });
    if (Array.isArray(msg.recent_activity)) recentActivity = msg.recent_activity;
    const who = (msg.actor && msg.actor.label) || "Host";
    pillEl.textContent = `Updated by ${who} · rev ${stateRevision}`;
    setAllStatuses(`Synced from ${who} (rev ${stateRevision})`);
    renderAll();
    drainMutationQueue();
  } else if (msg.type === "host.invoke.error") {
    const requestId = typeof msg.request_id === "string" ? msg.request_id : "";
    if (requestId) {
      if (!inFlightInvokes.has(requestId)) return;
      inFlightInvokes.delete(requestId);
      if (activeRequestId === requestId) {
        activeRequestId = null;
        clearActiveRequestTimer();
      }
    } else if (activeRequestId !== null) {
      inFlightInvokes.delete(activeRequestId);
      activeRequestId = null;
      clearActiveRequestTimer();
    }
    setAllStatuses(`Error: ${msg.message || msg.code}`);
    if (msg.code !== "apps.revision_conflict") {
      drainMutationQueue();
    }
  }
});

renderCatalog();
renderBuilder();
window.parent.postMessage(
  { protocol: "rocko-app-bridge", version: 1, type: "app.ready", app_id: APP_ID },
  "*"
);
