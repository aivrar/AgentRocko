const APP_ID = "rocko-app-manager";

let sessionNonce = null;
let hostOrigin = "*";
let stateRevision = 1;
let currentState = {
  pinned_apps: ["rocko-app-manager"],
  bookmarks: [],
  workspace_note: "",
};
let recentActivity = [];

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

function normalizeState(raw) {
  const s = raw && typeof raw === "object" ? raw : {};
  return {
    pinned_apps: Array.isArray(s.pinned_apps)
      ? s.pinned_apps.map(String).filter(Boolean)
      : ["rocko-app-manager"],
    bookmarks: Array.isArray(s.bookmarks)
      ? s.bookmarks.filter((b) => b && typeof b.repo === "string")
      : [],
    workspace_note: typeof s.workspace_note === "string" ? s.workspace_note : "",
  };
}

function invokeTool(tool, args) {
  if (!sessionNonce) {
    statusEl.textContent = "Waiting for Rocko bridge...";
    return;
  }
  statusEl.textContent = "Saving...";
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
    row.append(main, rmBtn);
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
  renderActivity();
  if (document.activeElement !== noteInput) {
    noteInput.value = currentState.workspace_note;
  }
}

for (const btn of tabButtons) {
  btn.addEventListener("click", () => {
    const view = btn.dataset.view;
    for (const b of tabButtons) b.setAttribute("aria-selected", String(b.dataset.view === view));
    for (const p of panels) p.classList.toggle("hidden", p.dataset.panel !== view);
  });
}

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

resetBtn.addEventListener("click", () => {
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
  const msg = event.data;
  if (!msg || msg.protocol !== "rocko-app-bridge" || msg.version !== 1 || msg.app_id !== APP_ID) {
    return;
  }
  if (msg.type === "host.init") {
    sessionNonce = msg.session_nonce;
    hostOrigin = msg.host_origin || "*";
    stateRevision = msg.state_revision || 1;
    currentState = normalizeState(msg.initial_state);
    recentActivity = Array.isArray(msg.recent_activity) ? msg.recent_activity : [];
    pillEl.textContent = `Connected · rev ${stateRevision}`;
    statusEl.textContent = "Ready";
    renderAll();
  } else if (msg.type === "host.invoke.result") {
    stateRevision = msg.state_revision || stateRevision;
    currentState = normalizeState(msg.result);
    if (Array.isArray(msg.recent_activity)) recentActivity = msg.recent_activity;
    const who = (msg.actor && msg.actor.label) || "You";
    pillEl.textContent = `${who} · rev ${stateRevision}`;
    statusEl.textContent = `Saved (rev ${stateRevision})`;
    renderAll();
  } else if (msg.type === "host.state.changed") {
    stateRevision = msg.state_revision || stateRevision;
    currentState = normalizeState(msg.state);
    if (Array.isArray(msg.recent_activity)) recentActivity = msg.recent_activity;
    const who = (msg.actor && msg.actor.label) || "Host";
    pillEl.textContent = `Updated by ${who} · rev ${stateRevision}`;
    statusEl.textContent = `Synced from ${who} (rev ${stateRevision})`;
    renderAll();
  } else if (msg.type === "host.invoke.error") {
    statusEl.textContent = `Error: ${msg.message || msg.code}`;
  }
});

window.parent.postMessage(
  { protocol: "rocko-app-bridge", version: 1, type: "app.ready", app_id: APP_ID },
  "*"
);
