"use strict";
// storage-engine part 2: the Storage panel on Settings > System. Keep settings (saved with the harness settings save,
// as the Connections page saves them), "Check storage" (inventory), ticks and a choice of limits, "Preview" (a plan:
// counts and bytes only) and one "Clean now" that applies that exact plan with its hash after a confirm repeating
// the numbers. The person's click and confirm here is the approval; the server takes an apply only from this page's
// own session (or from Rocko after the person's approval card). Every run is in the background on the server; this
// panel reads its status while it runs.
import {artifactSizeLabel} from "./ui-presentation.js";

export const STORAGE_POLL_MS = 2000;
export const STORAGE_MAX_POLLS = 600; // 20 minutes; the server's own bounds are 1 (check), 10 (preview) and 15 (clean).
export const STORAGE_SIZE_POLLS = 150; // 5 minutes of reading the measured-only folders' new sizes (4 x 20 s on the server).
const PATH = "/storage/actions";

// Reason words from the server, in plain words. An unknown word is shown with its underscores as spaces.
export const STORAGE_REASON_WORDS = Object.freeze({
  imported: "your own upload or import",
  references_over_bound: "too many uses to check",
  no_generation_record: "no record of the work that made it",
  pinned: "pinned",
  retained: "kept for a set time by the work that made it",
  owner_active: "its job is still running or can still resume",
  owner_unknown: "its job's state is not known",
  project: "used by a project",
  canvas: "on a canvas",
  component: "used by an installed component",
  system: "held by Agent Rocko",
  unknown_reference: "held by something this version does not know",
  curated: "organised in your library",
  lineage_parent: "other media were made from it",
  referenced: "still used somewhere",
  kept_by_settings: "kept by your keep settings",
  not_selected_by_limits: "newer than the chosen limit",
  not_a_real_folder: "not a real folder",
  recently_used: "used recently",
  recently_changed: "changed recently",
  symbolic_link: "a link (never followed)",
  other_volume: "on another disk",
  not_a_known_leftover: "not a known test leftover",
  not_fully_measured: "too large to measure fully",
  removal_unsupported: "this system cannot remove it safely",
  changed_since_plan: "changed since the preview",
  contents_changed_since_plan: "changed since the preview",
  used_since_plan: "used since the preview",
  in_use: "in use",
  missing: "already gone",
  not_done_deadline: "not reached in time",
  no_artifact_store: "the media library was not available",
  not_library_media: "not library media",
  not_imported: "not an upload",
  recently_ended: "ended recently",
  job_not_ended: "its job has not ended",
  no_end_time: "its job's end time is not recorded",
  capture_not_finished: "its job's work is still being collected from it",
  read_by_next_review: "the next review reads it",
  work_not_saved: "its work is not saved in the project or a patch",
  named_twice: "two job records name it",
  not_in_job_record: "no job record names it",
  job_record_unreadable: "its job record cannot be read",
  can_still_be_recovered: "can still be recovered",
  render_running: "its render is still running",
  owner_unreadable: "owner unreadable (its record cannot be read)",
  not_a_render_file: "not a file the render made"
});

// The keep settings this panel edits (harness settings). keep_media_days has its own "forever" choice (saved as 0).
export const STORAGE_MEDIA_DAYS_DEFAULT = 30;  // storage_cleanup.KEEP_DEFAULTS
export const STORAGE_KEEP_FIELDS = Object.freeze([
  ["keep_media_gb", "Most generated media kept (GB)", 1, 100000, "", "When generated media passes this size, the oldest that nothing protects go first. Blank: no size limit."],
  ["keep_work_days", "Keep work data for (days)", 1, 365, "14", "Test leftovers, working copies of ended CLI jobs and kept files of ended video renders older than this can be cleaned. Blank: 14."],
  ["project_copy_days", "Days before an unused project copy is cleared", 0, 365, "7", "Also how long an unused project clone cache is kept. 0: never. Blank: 7."],
  ["log_history_days", "Days of log history", 1, 365, "7", "No restart needed. Blank: 7."],
  ["log_disk_cap_mb", "Disk for logs (MB)", 256, 1048576, "2048", "No restart needed. Blank: 2048."],
  ["old_engine_copies", "Older engine copies kept", 0, 16, "0", "Raising it applies now; lowering it applies on restart. Blank: 0."],
  ["min_free_gb", "Least free space on the app disk (GB)", 1, 1000, "20", "Below this the automatic cleanup runs at once instead of waiting for its day, still only by these keep settings. Blank: 20."]
]);

// Who started a cleanup, and why one was cut short, in plain words (the server's last-run record).
const STORAGE_REQUESTED_BY = Object.freeze({ page: "from this page", assistant: "by Rocko after your approval", keeper: "by the automatic cleanup" });
const STORAGE_CUT_WORDS = Object.freeze({
  ar_stopping: "Agent Rocko was stopping",
  ar_stopped: "Agent Rocko stopped before it could finish",
  time_limit: "it reached its time limit",
  work_started: "other work started, so it stopped and runs again when Agent Rocko is idle",
  turned_off: "the automatic cleanup was turned off",
  settings_unreadable: "the keep settings could not be read"
});

export function storageCutWords(reason) {
  if (typeof reason !== "string") return "for a reason not recorded";
  if (reason.startsWith("error:")) return `an error (${reason.slice(6)})`;
  return STORAGE_CUT_WORDS[reason] ?? reason.replaceAll("_", " ");
}

export function storageAgoWords(atMs, nowMs = Date.now()) {
  if (!Number.isSafeInteger(atMs)) return "at an unknown time";
  const minutes = Math.max(0, Math.floor((nowMs - atMs) / 60000));
  if (minutes < 1) return "just now";
  const count = (value, word) => `${value} ${word}${value === 1 ? "" : "s"} ago`;
  if (minutes < 60) return count(minutes, "minute");
  const hours = Math.floor(minutes / 60);
  if (hours < 48) return count(hours, "hour");
  return count(Math.floor(hours / 24), "day");
}

// The last cleanup's account as the server saved it (also after a restart): who, when, what it freed, per category,
// and whether it was cut short and why.
// Keeper fix 6: an odd record (a missing or wrong row, a field of the wrong type) never stops the panel: what can be
// read is shown and the rest is left out.
const isObject = (value) => value !== null && typeof value === "object" && !Array.isArray(value);
const count = (value) => Number.isSafeInteger(value) && value >= 0 ? value : 0;

export function storageLastRunWords(record, nowMs = Date.now()) {
  if (!isObject(record)) return [];
  if (record.readable === false) return ["The record of the last cleanup could not be read."];
  const who = STORAGE_REQUESTED_BY[record.requested_by];
  const named = (words) => who ? `${words} ${who}` : words;
  if (record.state === "running") return [`${named("A cleanup")} is going on (started ${storageAgoWords(record.started_at_ms, nowMs)}).`];
  const lines = [`${named("Last cleanup")}, ${storageAgoWords(record.finished_at_ms ?? record.started_at_ms, nowMs)}: ${size(record.freed_bytes)} freed.`];
  for (const row of Object.values(isObject(record.by_category) ? record.by_category : {})) {
    if (!isObject(row)) continue;
    const kept = isObject(row.kept) ? reasonLine(row.kept) : "";
    const failed = isObject(row.failed) && Object.keys(row.failed).length > 0;
    if (count(row.deleted) || count(row.not_done) || kept || failed) {
      const title = typeof row.title === "string" ? row.title : "Other";
      lines.push(`${title}: ${items(count(row.deleted))} removed, ${size(row.freed_bytes)}${kept ? `; kept: ${kept}` : ""}${count(row.not_done) ? `; ${items(count(row.not_done))} not reached` : ""}.`);
    }
  }
  if (typeof record.disk_low_words === "string") lines.push(`The disk was low: ${record.disk_low_words}.`);
  if (record.cut_short === true) lines.push(`It was cut short: ${storageCutWords(record.cut_reason)}.`);
  return lines;
}

function element(tagName, className = "", text = null) {
  const node = document.createElement(tagName);
  if (className) node.className = className;
  if (text !== null && text !== undefined) node.textContent = String(text);
  return node;
}

function button(text, className, focusKey) {
  const node = element("button", className, text);
  node.type = "button";
  node.dataset.focusKey = focusKey;
  return node;
}

export function storageReasonWords(word) {
  return STORAGE_REASON_WORDS[word] ?? String(word).replaceAll("_", " ");
}

function size(bytes) {
  return Number.isSafeInteger(bytes) && bytes >= 0 ? artifactSizeLabel(bytes) : "unknown size";
}

function items(count) {
  if (!Number.isSafeInteger(count)) return "some items";
  return `${count} ${count === 1 ? "item" : "items"}`;
}

function reasonLine(counts) {
  // {reason: {count, bytes}} (inventory) or {reason: count} (clean): one plain list.
  return Object.entries(counts !== null && typeof counts === "object" ? counts : {}).filter(([, value]) => typeof value === "number" || (value !== null && typeof value === "object")).map(([word, value]) => typeof value === "number"
    ? `${storageReasonWords(word)}: ${items(value)}`
    : `${storageReasonWords(word)}: ${items(value.count)} (${size(value.bytes)})`).join("; ");
}

// The confirm's words: the plan's own numbers, per category, and the person's uploads said plainly.
export function storageConfirmText(plan) {
  const lines = Object.values(plan.summary).filter((row) => row.count > 0)
    .map((row) => `${row.title}: ${items(row.count)}, ${size(row.bytes)}${typeof row.about === "string" && row.about
      ? ` (${row.about.replace(/\.$/, "")})` : ""}`);
  return [`Clean now removes ${items(plan.total_count)} (${size(plan.total_bytes)}):`, ...lines,
    ...(plan.includes_imported ? ["This includes your own uploaded files."] : []),
    "Each item is checked again first; anything that became protected stays. This cannot be undone."].join("\n");
}

// The model's cleanup tool and its approval card (app.js). The request comes as payload_json (a JSON string) or, from
// the current tool schema, as payload (an object); both name the plan and its hash.
export const STORAGE_APPLY_TOOL = "application.storage.manage.effects";
const PLAN_ID = /^storage-plan-[0-9a-f]{32}$/;
const SHA256 = /^[0-9a-f]{64}$/;

function toolPayload(args) {
  let payload = args?.payload;
  if (typeof args?.payload_json === "string") {
    try { payload = JSON.parse(args.payload_json); } catch (_error) { payload = null; }
  }
  return payload !== null && typeof payload === "object" && !Array.isArray(payload) ? payload : null;
}

export function storageApplyRequest(args) {
  const payload = toolPayload(args);
  if (payload === null) return null;
  if (typeof payload.plan_id !== "string" || !PLAN_ID.test(payload.plan_id)) return null;
  if (typeof payload.review_sha256 !== "string" || !SHA256.test(payload.review_sha256)) return null;
  return { plan_id: payload.plan_id, review_sha256: payload.review_sha256 };
}

// --- giving disk space back to Windows (disk_shrink on the server) ---------------------------------------------------
// The same effect tool takes {"action":"shrink"} with disks and restart, cancel, or automatic on/off.
const SHRINK_DISKS = Object.freeze(["app", "runtimes", "models"]);
const SHRINK_NAMES = Object.freeze({ app: "Main disk", runtimes: "Runtime disk", models: "Model disk" });
export const SHRINK_WARNINGS = "Agent Rocko cannot be started until it ends, and it cannot be stopped halfway. Do not unplug the drive or shut down Windows meanwhile. The main disk gets a safety copy before its first shrink.";

const GB = 10 ** 9;
const SHRINK_DURATION = "The time depends on the size of the disk file and how much space comes back. It can take from minutes to hours.";

function shrinkSize(bytes) {
  const unit = bytes >= 10 * GB ? GB : GB / 10;
  const remainder = bytes % unit;
  const rounded = (bytes - remainder) / unit + (remainder >= unit / 2 ? 1 : 0);
  return unit === GB ? `${rounded} GB` : `${(rounded / 10).toFixed(1)} GB`;
}

function minutesWords(minutes, needsSafetyCopy) {
  const duration = minutes === 1 ? "about 1 minute" : `about ${minutes} minutes`;
  const copy = needsSafetyCopy ? ", including a one-time safety copy of the main disk," : "";
  return `${duration}${copy} and it can take longer`;
}

// The one confirmation before a shrink request: each chosen disk, the total time and the warnings. rows are the
// server's shrink_status disks; a figure it does not know is said to be not known, never guessed.
export function storageShrinkConfirmText(rows, disks, { restart = false, now = false } = {}) {
  const chosen = (Array.isArray(rows) ? rows : []).filter((row) => isObject(row) && disks.includes(row.disk));
  const lines = chosen.map((row) => {
    const name = typeof row.name === "string" ? row.name : SHRINK_NAMES[row.disk] ?? row.disk;
    const back = Number.isSafeInteger(row.can_come_back_bytes) ? `about ${shrinkSize(row.can_come_back_bytes)} comes back` : "how much comes back is not known yet";
    const time = Number.isSafeInteger(row.minutes) ? minutesWords(row.minutes, row.needs_safety_copy === true) : "time not known yet";
    return `${name}: ${back}, ${time}.`;
  });
  const known = chosen.length > 0 && chosen.length === disks.length && chosen.every((row) => Number.isSafeInteger(row.minutes));
  const total = chosen.reduce((sum, row) => sum + (Number.isSafeInteger(row.minutes) ? row.minutes : 0), 0);
  return [now ? "Close Agent Rocko now and give disk space back to Windows:" : "Give disk space back to Windows the next time Agent Rocko closes:",
    ...lines,
    known ? `In all, ${minutesWords(total, chosen.some((row) => row.needs_safety_copy === true))}.`
      : "How long it takes in all is not known yet.",
    SHRINK_DURATION,
    restart ? "Agent Rocko starts again by itself when it is done." : "It runs after Agent Rocko closes.",
    SHRINK_WARNINGS].join("\n");
}

export function storageApprovalTitle(args) {
  return toolPayload(args)?.action === "shrink" ? "Give disk space back to Windows" : "Clean up storage";
}

async function shrinkApprovalWords(applicationClient, payload) {
  if (payload.cancel === true) return "Withdraw the request to give disk space back to Windows at the next close.";
  if (payload.automatic === "off") return "Stop giving disk space back to Windows by itself at close; it then happens only when you ask.";
  if (payload.automatic === "on") return `Give disk space back to Windows by itself when Agent Rocko closes and enough can come back to be worth the wait. ${SHRINK_WARNINGS}`;
  const disks = Array.isArray(payload.disks) ? payload.disks.filter((disk) => SHRINK_DISKS.includes(disk)) : [];
  if (!disks.length || disks.length !== payload.disks.length) return "This request names no disk Agent Rocko knows, so what it would do cannot be shown. Decline it: Agent Rocko refuses it.";
  let rows = [];
  try {
    rows = (await applicationClient.invoke(PATH, { method: "POST", body: { action: "shrink_status" }, readOnly: true }))?.disks;
  } catch (_error) {
    rows = [];
  }
  const shown = Array.isArray(rows) && rows.length ? rows : disks.map((disk) => ({ disk, name: SHRINK_NAMES[disk] }));
  return storageShrinkConfirmText(shown, disks, { restart: payload.restart === true }).replaceAll("\n", " ");
}

// The card's words for a cleanup: the server's own numbers for that exact plan, or why they cannot be shown. Never
// rejects and never returns empty words. A shrink request's card says what it asks, how long it takes and the warnings.
export async function storageApprovalWords(applicationClient, args) {
  const payload = toolPayload(args);
  if (payload?.action === "shrink") {
    try { return await shrinkApprovalWords(applicationClient, payload); } catch (_error) { return `Give disk space back to Windows. ${SHRINK_WARNINGS}`; }
  }
  const request = storageApplyRequest(args);
  if (!request) {
    return "This cleanup request names no valid plan and hash, so what it would remove cannot be shown. Decline it: Agent Rocko refuses a cleanup without its plan.";
  }
  let plan;
  try {
    const status = await applicationClient.invoke(PATH, { method: "POST", body: { action: "status", plan_id: request.plan_id }, readOnly: true });
    plan = status?.plan;
  } catch (_error) {
    return "What this cleanup would remove could not be read from Agent Rocko just now, so it is not shown. Decline it unless you know what it removes.";
  }
  if (!plan) {
    return "This cleanup's plan is no longer kept (already used, older than an hour, or Agent Rocko restarted), so what it would remove is not shown. Approving it would be refused; decline it and ask for a new plan.";
  }
  if (plan.review_sha256 !== request.review_sha256 || typeof plan.card_words !== "string" || !plan.card_words) {
    return "This cleanup's hash does not match its plan, so what it would remove is not shown. Approving it would be refused; decline it and ask for a new plan.";
  }
  return plan.card_words;
}

export function createStoragePanel({ applicationClient, reportError = () => {}, confirm = (text) => window.confirm(text),
  setTimer = setTimeout, clearTimer = clearTimeout, makeId = () => `storage-keep-${Date.now()}-${Math.random().toString(16).slice(2)}`,
  shutdown = null }) {
  const root = element("section", "settings-update-list");
  root.dataset.storagePanel = "true";
  const keepBox = element("div");
  const checkBox = element("div");
  const chooseBox = element("div");
  const planBox = element("div");
  const resultBox = element("div");
  const lastRunBox = element("div");
  lastRunBox.dataset.storageLastRun = "true";
  const message = element("p", "settings-bounded-note");
  message.setAttribute("role", "status");
  const check = button("Check storage", "button secondary", "settings.system.storage.check");
  const preview = button("Preview", "button secondary", "settings.system.storage.preview");
  const clean = button("Clean now", "button primary", "settings.system.storage.clean");
  const saveKeep = button("Save keep settings", "button secondary", "settings.system.storage.save");
  const measureAgain = button("Measure these folders again", "button secondary", "settings.system.storage.measure");
  root.append(element("h4", "", "Storage"),
    element("p", "settings-bounded-note", "What Agent Rocko keeps on disk, what could be cleaned and what is protected. Check storage and Preview change nothing; only Clean now removes, and only the items its preview listed, each checked again first. Your own uploads are never cleaned unless you tick them."),
    keepBox, lastRunBox, check, checkBox, chooseBox, preview, planBox, clean, resultBox);
  // Giving disk space back to Windows: read when the person opens it; a request goes to the Windows guardian, which
  // does it after Agent Rocko closes. shutdown: the app's own Shut down (its dialog asks once more).
  const shrinkBox = element("details", "settings-update-list");
  shrinkBox.dataset.storageShrink = "true";
  const shrinkBody = element("div");
  const shrinkLater = button("Shrink at the next close", "button secondary", "settings.system.storage.shrink-later");
  const shrinkNow = button("Close Agent Rocko and shrink now", "button primary", "settings.system.storage.shrink-now");
  const cancelShrink = button("Cancel", "button secondary", "settings.system.storage.shrink-cancel");
  const automaticBox = element("input");
  automaticBox.type = "checkbox";
  automaticBox.dataset.field = "shrink_automatic";
  const automaticLabel = element("label");
  automaticLabel.append(automaticBox, " Also shrink by itself at close when it is worth the wait");
  shrinkBox.append(element("summary", "", "Give disk space back to Windows"),
    element("p", "settings-bounded-note", "Deleting files frees space inside Agent Rocko's disk files, but Windows gets it back only when a disk file is made smaller. Open this to see how much can come back from each disk and how long it takes."),
    shrinkBody);
  root.append(shrinkBox, message);
  // Linux portable: a Linux host has no Windows disk file to give space back to; the box stays hidden and unread.
  // The host is known once the UI session is open, so it is checked again after the first storage read.
  const linuxHost = () => applicationClient.hostPlatform?.() === "linux";
  shrinkBox.hidden = linuxHost() || typeof applicationClient.readHostPlatform === "function";

  let status = null, harness = null, keepDraft = null, keepPending = null;
  let running = null, timer = null, polls = 0, disposed = false, plan = null, inventory = null, applied = null;
  let folderSizes = null, sizeTimer = null, sizePolls = 0;
  let mode = "settings", days = "30";
  const ticked = new Map();

  async function call(body, readOnly) {
    return applicationClient.invoke(PATH, { method: "POST", body, readOnly });
  }

  function say(text) { message.textContent = text || ""; }

  function failure(error, what) {
    if (error?.code === "storage.busy") return say(error.message || "Another storage run is going on; wait for it to finish.");
    reportError(`settings.storage.${what}`, error);
    say(error?.message ? `${error.message}` : `The storage ${what} did not work. Try again.`);
  }

  function enable() {
    const busy = running !== null || status?.running != null;
    check.disabled = busy;
    preview.disabled = busy || !status || chosen().length === 0;
    clean.disabled = busy || !plan || plan.total_count === 0;
    clean.hidden = !plan;
    saveKeep.disabled = keepPending !== null || !harness;
    measureAgain.disabled = busy || Boolean(folderSizes?.measuring);
  }

  function chosen() {
    return [...ticked.entries()].filter(([, on]) => on).map(([id]) => id);
  }

  function limits() {
    if (mode === "settings") return null;
    if (mode === "everything") return { older_than_days: 0 };
    return { older_than_days: Number(days) };
  }

  // --- keep settings ------------------------------------------------------------------------------------------------
  function drawKeep() {
    const group = element("fieldset", "settings-update-list");
    group.append(element("legend", "", "Keep settings"));
    if (!harness) {
      group.append(element("small", "", keepPending ? "Saving…" : "Reading the keep settings…"));
      keepBox.replaceChildren(group);
      return;
    }
    // storage-keep: unset means the default, 30 days; Forever saves 0 (owner decision 2026-11-24).
    const mediaDays = keepDraft.keep_media_days ?? STORAGE_MEDIA_DAYS_DEFAULT;
    const forever = element("select");
    forever.dataset.focusKey = "settings.system.storage.keep-media";
    for (const [value, text] of [["forever", "Forever"], ["days", "For a number of days"]]) {
      const option = element("option", "", text);
      option.value = value;
      forever.append(option);
    }
    forever.value = mediaDays ? "days" : "forever";
    const mediaInput = element("input");
    mediaInput.type = "number"; mediaInput.min = "1"; mediaInput.max = "3650"; mediaInput.step = "1";
    mediaInput.value = mediaDays ? String(mediaDays) : "";
    mediaInput.hidden = !mediaDays;
    mediaInput.setAttribute("aria-label", "Days generated media is kept");
    forever.addEventListener("change", () => {
      if (forever.value === "forever") keepDraft.keep_media_days = 0;
      else keepDraft.keep_media_days = Number(mediaInput.value) || STORAGE_MEDIA_DAYS_DEFAULT;
      drawKeep();
    });
    const defaultNote = element("small", "", `Using the ${STORAGE_MEDIA_DAYS_DEFAULT}-day default for unreferenced generated media. Your own uploads and imports are never cleaned automatically; choose Forever to keep generated media indefinitely.`);
    defaultNote.dataset.keepMediaDefault = "true";
    defaultNote.hidden = keepDraft.keep_media_days != null;
    function updateMediaDays() {
      // A blank field uses the default. Forever has its own choice.
      if (mediaInput.value === "") delete keepDraft.keep_media_days;
      else keepDraft.keep_media_days = Number(mediaInput.value) || NaN;
      defaultNote.hidden = keepDraft.keep_media_days != null;
    }
    mediaInput.addEventListener("input", updateMediaDays);
    mediaInput.addEventListener("change", updateMediaDays);
    const mediaLabel = element("label", "", "Keep generated media for: ");
    mediaLabel.append(forever, mediaInput);
    group.append(mediaLabel, element("small", "", `1–3650 days; ${STORAGE_MEDIA_DAYS_DEFAULT} unless you change it. Only media whose work has finished goes; a running job, a project, a canvas or a pin keeps it. Forever: generated media is never cleaned for its age (a size cap, if you set one, still applies). Your own uploads never are.`));
    group.append(defaultNote);
    const keeperBox = element("input");
    keeperBox.type = "checkbox";
    keeperBox.dataset.field = "storage_keeper";
    keeperBox.checked = keepDraft.storage_keeper !== false;
    keeperBox.addEventListener("change", () => {
      if (keeperBox.checked) delete keepDraft.storage_keeper; else keepDraft.storage_keeper = false;
    });
    const keeperLabel = element("label");
    keeperLabel.append(keeperBox, " Clean automatically by these keep settings");
    group.append(keeperLabel, ...keeperWords().map((line) => element("small", "", line)));
    for (const [field, label, low, high, blank, hint] of STORAGE_KEEP_FIELDS) {
      const input = element("input");
      input.type = "number"; input.min = String(low); input.max = String(high); input.step = "1"; input.placeholder = blank;
      input.value = keepDraft[field] ?? "";
      input.dataset.field = field;
      input.addEventListener("change", () => {
        if (input.value === "") delete keepDraft[field]; else keepDraft[field] = Number(input.value);
      });
      const row = element("label", "", `${label}: `);
      row.append(input);
      group.append(row, element("small", "", `${low}–${high}. ${hint}`));
    }
    group.append(element("small", "", "Days of log history and Disk for logs are also on the Connections page; both places change the same setting."), saveKeep);
    keepBox.replaceChildren(group);
    enable();
  }

  function keeperWords() {
    const keeper = status?.keeper;
    if (!keeper) return ["The automatic cleanup is not running in this Agent Rocko."];
    const lines = typeof keeper.what_it_does === "string" ? [keeper.what_it_does] : [];
    if (keeper.enabled === false) lines.push("It is off.");
    else if (keeper.enabled === null) lines.push("The settings could not be read, so it does nothing.");
    if (keeper.running) lines.push("It is running now.");
    const last = isObject(keeper.last_pass) ? keeper.last_pass : null;
    if (last?.state === "ended") {
      lines.push(`It last ran ${storageAgoWords(last.finished_at_ms)} and freed ${size(last.freed_bytes)}${last.cut_short ? ` (cut short: ${storageCutWords(last.cut_reason)})` : ""}.`);
      if (typeof last.disk_low_words === "string") lines.push(`The disk was low: ${last.disk_low_words}.`);
    } else if (!last) {
      lines.push("It has not run yet.");
    }
    return lines;
  }

  function keepProblem() {
    const media = keepDraft.keep_media_days;
    if (media !== undefined && media !== 0 && (!Number.isSafeInteger(media) || media < 1 || media > 3650)) return "Keep generated media for: 1–3650 days.";
    for (const [field, label, low, high] of STORAGE_KEEP_FIELDS) {
      const value = keepDraft[field];
      if (value !== undefined && (!Number.isSafeInteger(value) || value < low || value > high)) return `${label}: ${low}–${high}.`;
    }
    return null;
  }

  async function readKeep() {
    try {
      const value = await applicationClient.invoke("/models/fleet", { method: "POST", body: { action: "endpoints.status" }, readOnly: true });
      const saved = value?.harness?.saved;
      if (!saved || !Number.isSafeInteger(saved.revision) || !saved.settings || typeof saved.settings !== "object") throw new Error("The keep settings could not be read.");
      if (disposed) return;
      harness = { revision: saved.revision, settings: saved.settings };
      keepDraft = structuredClone(saved.settings);
    } catch (error) {
      if (disposed) return;
      reportError("settings.storage.keep", error);
      keepBox.replaceChildren(element("p", "settings-bounded-note", "The keep settings could not be read. Refresh to try again."));
      return;
    }
    drawKeep();
  }

  saveKeep.addEventListener("click", async () => {
    if (!harness || keepPending) return;
    const problem = keepProblem();
    if (problem) return say(problem);
    keepPending = { action: "endpoints.harness_save", settings: structuredClone(keepDraft),
      expected_revision: harness.revision, command_id: makeId() };
    enable();
    try {
      const result = await applicationClient.invoke("/models/fleet", { method: "POST", body: keepPending });
      if (result?.saved?.revision !== keepPending.expected_revision + 1) throw new Error("The settings receipt is invalid.");
      // The owner (2026-11-24): saved settings apply now; the server names any that wait for a restart.
      const waiting = Array.isArray(result.restart_fields) && result.restart_fields.length
        ? ` These wait for a restart: ${result.restart_fields.map(field => typeof result.not_applied?.[field] === "string"
          ? `${field} (not applied yet: ${result.not_applied[field]})` : field).join(", ")}.` : "";
      say(`Keep settings saved. The next check and preview use them.${waiting}`);
      keepPending = null;
      harness = null;
      await readKeep();
    } catch (error) {
      keepPending = null;
      failure(error, "settings save");
    }
    enable();
  });

  // --- check, preview, clean --------------------------------------------------------------------------------------
  function drawCategories() {
    const rows = [];
    if (status) {
      const list = element("ul");
      for (const category of status.categories.filter((row) => row.cleanable)) {
        // Categories the person chooses (the server's chosen_only: their own uploads, CLI job copies, kept render
        // files) start unticked; the keeper never cleans them either.
        if (!ticked.has(category.id)) ticked.set(category.id, category.chosen_only !== true && category.id !== "media.imported");
        const box = element("input");
        box.type = "checkbox";
        box.checked = ticked.get(category.id);
        box.dataset.category = category.id;
        box.addEventListener("change", () => { ticked.set(category.id, box.checked); enable(); });
        const label = element("label");
        label.append(box, ` ${category.id === "media.imported" ? "Your own uploaded files (uploads and imports)" : category.title}`);
        const item = element("li");
        item.append(label);
        if (category.about) item.append(element("small", "", category.about));
        list.append(item);
      }
      const choice = element("select");
      choice.dataset.focusKey = "settings.system.storage.mode";
      for (const [value, text] of [["settings", "By my keep settings"], ["everything", "Everything that is not protected"], ["older", "Older than a number of days"]]) {
        const option = element("option", "", text);
        option.value = value;
        choice.append(option);
      }
      choice.value = mode;
      choice.addEventListener("change", () => { mode = choice.value; plan = null; drawCategories(); drawPlan(); });
      const olderInput = element("input");
      olderInput.type = "number"; olderInput.min = "0"; olderInput.max = "36500"; olderInput.step = "1"; olderInput.value = days;
      olderInput.hidden = mode !== "older";
      olderInput.setAttribute("aria-label", "Older than days");
      olderInput.addEventListener("change", () => { days = olderInput.value; });
      const how = element("label", "", "What to clean: ");
      how.append(choice, olderInput);
      rows.push(element("strong", "", "Choose what to clean"), list, how);
      if (ticked.get("media.imported") && mode === "settings") {
        rows.push(element("small", "", "Your own uploads are cleaned only with \"Everything that is not protected\" or \"Older than\", never by the keep settings."));
      }
    }
    chooseBox.replaceChildren(...rows);
    enable();
  }

  function drawInventory() {
    const rows = [];
    if (inventory) {
      const list = element("ul");
      for (const row of inventory.categories) {
        const item = element("li");
        if (!row.cleanable) {
          const last = folderSizes?.folders?.[row.id] ?? (row.size_from === "last_measured" ? { bytes: row.bytes, complete: row.size_complete, measured_at_ms: row.measured_at_ms } : null);
          const measuring = folderSizes ? folderSizes.measuring : row.measuring;
          item.append(element("strong", "", last
            ? `${row.title}: ${last.complete ? "" : "at least "}${size(last.bytes)}, measured ${storageAgoWords(last.measured_at_ms)}${measuring ? " (measuring again…)" : ""}`
            : `${row.title}: ${measuring ? "measuring…" : "not measured yet"}`));
          item.append(element("small", "", `Measured only. ${row.why_not_cleaned}`));
          if (row.note) item.append(element("small", "", row.note));
          list.append(item);
          continue;
        }
        item.append(element("strong", "", `${row.title}: ${row.size_complete ? "" : "at least "}${size(row.bytes)} (${items(row.count)})`));
        if (row.cleanable) {
          item.append(element("p", "", row.would_free_count
            ? `Your keep settings would free ${items(row.would_free_count)} (${size(row.would_free_bytes)}).`
            : "Your keep settings would free nothing here now."));
          if (row.about) item.append(element("small", "", row.about));
          const kept = reasonLine(row.protected);
          if (kept) item.append(element("small", "", `Kept: ${kept}.`));
        } else {
          item.append(element("small", "", `Measured only. ${row.why_not_cleaned}`));
        }
        if (row.note) item.append(element("small", "", row.note));
        list.append(item);
      }
      rows.push(list, measureAgain);
      measureAgain.disabled = Boolean(folderSizes?.measuring) || running !== null;
      if (Number.isSafeInteger(inventory.free_bytes)) rows.push(element("p", "", `Free on this disk: ${size(inventory.free_bytes)}.`));
      if (inventory.no_generation_record?.count) {
        rows.push(element("small", "", `${items(inventory.no_generation_record.count)} (${size(inventory.no_generation_record.bytes)}) in the media library are in no category: ${inventory.no_generation_record.why}.`));
      }
      if (!inventory.complete) rows.push(element("small", "", "Some sizes are lower bounds: the check stopped at its time limit."));
      if (inventory.settings?.readable === false) rows.push(element("p", "settings-bounded-note", "The keep settings could not be read, so they would clean nothing."));
    }
    checkBox.replaceChildren(...rows);
  }

  function drawPlan() {
    const rows = [];
    if (plan) {
      rows.push(element("strong", "", plan.total_count ? `Preview: ${items(plan.total_count)}, ${size(plan.total_bytes)}` : "Preview: nothing to clean with this choice."));
      const list = element("ul");
      for (const row of plan.rows) {
        const sum = plan.summary[row.id];
        const item = element("li", "", `${row.title}: ${items(sum.count)}, ${size(sum.bytes)}`);
        const kept = reasonLine(row.protected);
        if (kept) item.append(element("small", "", ` · kept: ${kept}`));
        list.append(item);
      }
      rows.push(list);
      if (plan.includes_imported) rows.push(element("p", "settings-bounded-note", "This includes your own uploaded files."));
      if (plan.truncated) rows.push(element("small", "", "The preview stopped at its limit; clean and preview again for the rest."));
      if (plan.settings_unreadable) rows.push(element("p", "settings-bounded-note", "The keep settings could not be read, so nothing is planned from them."));
      rows.push(element("small", "", `This preview can be used until ${new Date(plan.expires_at_ms).toLocaleTimeString()}.`));
    }
    planBox.replaceChildren(...rows);
    enable();
  }

  function drawApplied() {
    const rows = [];
    if (applied) {
      rows.push(element("strong", "", `Cleaned: ${size(applied.freed_bytes)} freed.`));
      const list = element("ul");
      for (const row of Object.values(applied.categories)) {
        const item = element("li", "", `${row.title}: ${items(row.deleted)} removed, ${size(row.freed_bytes)} freed`);
        const kept = reasonLine(row.kept);
        if (kept) item.append(element("small", "", ` · kept: ${kept}`));
        const failed = Object.entries(row.failed ?? {}).map(([word, count]) => `${word}: ${count}`).join("; ");
        if (failed) item.append(element("small", "", ` · failed: ${failed}`));
        if (row.not_done) item.append(element("small", "", ` · not reached in time: ${row.not_done}`));
        list.append(item);
      }
      rows.push(list);
      const counter = applied.freed_by_cleanups;
      if (counter?.readable) rows.push(element("p", "", `${size(counter.freed_bytes)} freed by cleanups so far. This space is free inside Agent Rocko's disk file; the file itself has not been made smaller.`));
      if (applied.counter_problem) rows.push(element("small", "", `The freed counter: ${applied.counter_problem.replaceAll("_", " ")}.`));
      // The server's offer after a cleanup: enough can now come back to Windows to be worth the wait.
      if (!linuxHost() && typeof applied.give_back?.words === "string") {
        const note = element("p", "settings-bounded-note", `${applied.give_back.words} `);
        note.dataset.giveBack = "true";
        const show = button("Show how to give it back", "button secondary", "settings.system.storage.give-back");
        show.addEventListener("click", () => {
          if (shrinkBox.open) readShrink(); else shrinkBox.open = true;
          shrinkBox.scrollIntoView?.();
        });
        note.append(show);
        rows.push(note);
      }
    }
    resultBox.replaceChildren(...rows);
  }

  function drawLastRun() {
    let lines;
    try { lines = storageLastRunWords(status?.last_run); } catch (_error) { lines = ["The record of the last cleanup could not be shown."]; }
    lastRunBox.replaceChildren(...lines.map((line) => element("p", "", line)));
  }

  function finish(answer) {
    const action = running?.action;
    running = null;
    if (answer.error) say(answer.error.message || `The storage ${action} did not finish.`);
    else if (answer.result && action === "inventory") {
      inventory = answer.result;
      if (folderSizes) folderSizes = { ...folderSizes, measuring: Boolean(inventory.categories?.some((row) => !row.cleanable && row.measuring)) };
      drawInventory(); say(""); followSizes();
    }
    else if (answer.result && action === "plan") { plan = answer.result; drawPlan(); say(""); }
    else if (answer.result && action === "apply") { applied = answer.result; plan = null; drawPlan(); drawApplied(); say(""); refreshStatus(); }
    enable();
  }

  function poll() {
    if (disposed || !running) return;
    if (polls >= STORAGE_MAX_POLLS) {
      running = null;
      say("Status is no longer refreshing. The run may still be going on; reopen this page to check.");
      return enable();
    }
    polls += 1;
    timer = setTimer(async () => {
      timer = null;
      if (disposed || !running) return;
      try {
        const value = await call({ action: "status" }, true);
        if (disposed || !running) return;
        status = value;
        const key = { inventory: "last_inventory", plan: "last_plan", apply: "last_apply" }[running.action];
        drawLastRun();
        if (value.last_error?.run === running.run) return finish({ error: value.last_error });
        if (key && value[key]?.run === running.run) return finish({ result: value[key] });
        if (value.running?.run !== running.run) {
          say(key ? "That storage run already finished; reopen or refresh to see the latest result." : "");
          return finish({});
        }
        poll();
      } catch (error) {
        if (disposed) return;
        running = null;
        failure(error, "status");
        enable();
      }
    }, STORAGE_POLL_MS);
  }

  // The measured-only folders are measured in the background on the server: read their sizes until it is done.
  function followSizes() {
    const measuring = folderSizes?.measuring || inventory?.categories?.some((row) => !row.cleanable && row.measuring);
    if (disposed || sizeTimer || !measuring) return;
    if (sizePolls >= STORAGE_SIZE_POLLS) return;
    sizePolls += 1;
    sizeTimer = setTimer(async () => {
      sizeTimer = null;
      if (disposed) return;
      try {
        const value = await call({ action: "status" }, true);
        if (disposed) return;
        status = value;
        folderSizes = value.folder_sizes ?? null;
        drawInventory();
        if (folderSizes?.measuring) followSizes();
      } catch (_error) {
        // The sizes stay as last shown; Check storage reads them again.
      }
    }, STORAGE_POLL_MS);
  }

  async function refreshStatus() {
    try {
      const value = await call({ action: "status" }, true);
      if (disposed) return;
      status = value;
      folderSizes = value.folder_sizes ?? folderSizes;
      drawLastRun();
      if (harness) drawKeep();
    } catch (_error) {
      // The last cleanup's account is shown again on the next status read.
    }
  }

  async function start(body, waiting) {
    say(waiting);
    running = { action: body.action, run: null };
    enable();
    try {
      const answer = await call(body, body.action !== "apply");
      if (disposed) return;
      if (!answer.running) return finish(answer);
      running.run = answer.run;
      polls = 0;
      poll();
    } catch (error) {
      if (disposed) return;
      running = null;
      failure(error, body.action === "apply" ? "cleanup" : body.action === "plan" ? "preview" : "check");
      enable();
    }
  }

  // --- give disk space back to Windows -------------------------------------------------------------------------------
  let shrink = null, shrinkAsking = false;
  const shrinkTicked = new Map();
  const shrinkTicks = [];

  function shrinkChosen() {
    return shrinkTicks.filter((tick) => tick.checked && tick.dataset.choosable === "true").map((tick) => tick.dataset.shrinkDisk);
  }

  function enableShrink() {
    const off = shrinkAsking || shrink?.available !== true || shrink?.takes_requests !== true;
    shrinkLater.disabled = shrinkNow.disabled = off || shrinkChosen().length === 0;
    cancelShrink.disabled = automaticBox.disabled = off;
    for (const tick of shrinkTicks) tick.disabled = off || tick.dataset.choosable !== "true";
  }

  function drawShrink() {
    shrinkTicks.length = 0;
    if (shrink?.available !== true) {
      shrinkBody.replaceChildren(element("p", "settings-bounded-note", shrink?.reason || "Not available in this session."));
      return;
    }
    const rows = [];
    if (typeof shrink.note === "string") rows.push(element("p", "settings-bounded-note", shrink.note));
    const disks = Array.isArray(shrink.disks) ? shrink.disks.filter(isObject) : [];
    if (!disks.length) rows.push(element("p", "", "The Windows guardian has not reported any disk file yet."));
    const list = element("ul");
    for (const row of disks) {
      const worthWaiting = Number.isSafeInteger(row.minutes) && row.minutes > 0
        && Number.isSafeInteger(row.can_come_back_bytes) && row.can_come_back_bytes >= GB * row.minutes;
      const tick = element("input");
      tick.type = "checkbox";
      tick.dataset.shrinkDisk = row.disk;
      tick.dataset.choosable = String(row.choosable === true);
      tick.checked = row.choosable === true && (shrinkTicked.get(row.disk) ?? worthWaiting);
      tick.addEventListener("change", () => { shrinkTicked.set(row.disk, tick.checked); enableShrink(); });
      shrinkTicks.push(tick);
      const label = element("label");
      label.append(tick, ` ${typeof row.name === "string" ? row.name : row.disk}`);
      const item = element("li");
      item.append(label, element("small", "", typeof row.words === "string" ? row.words : ""));
      list.append(item);
    }
    rows.push(list);
    const pending = isObject(shrink.pending_once) && Array.isArray(shrink.pending_once.disks) ? shrink.pending_once : null;
    if (pending?.disks.length) {
      rows.push(element("p", "", `Requested: ${pending.disks.map((disk) => (SHRINK_NAMES[disk] ?? String(disk)).toLowerCase()).join(", ")}, the next time Agent Rocko closes${pending.restart ? "; then Agent Rocko starts again" : ""}.${pending.taken ? "" : " The Windows guardian has not taken the request yet."}`), cancelShrink);
    }
    automaticBox.checked = (shrink.automatic_requested ?? shrink.automatic) === "on";
    rows.push(automaticLabel, element("small", "", "Off unless you turn it on. On: the Windows guardian gives space back by itself when Agent Rocko closes and enough can come back to be worth the wait."));
    rows.push(shrinkLater, ...(shutdown ? [shrinkNow] : []));
    if (typeof shrink.facts === "string") rows.push(element("small", "", shrink.facts));
    shrinkBody.replaceChildren(...rows);
    enableShrink();
  }

  async function readShrink() {
    try {
      await applicationClient.readHostPlatform?.();
      if (disposed || linuxHost()) { shrinkBox.hidden = true; return; }
      const value = await call({ action: "shrink_status" }, true);
      if (disposed) return;
      shrink = value;
      drawShrink();
    } catch (error) {
      if (disposed) return;
      reportError("settings.storage.shrink", error);
      shrinkBody.replaceChildren(element("p", "settings-bounded-note", error?.message || "What can be given back could not be read. Close this and open it again to retry."));
    }
  }

  // One request at a time; words: the confirmation, or null for none. True when the server took the request.
  async function askShrink(body, words) {
    if (shrinkAsking || shrinkBox.hidden || linuxHost()) return false;
    if (words !== null && !confirm(words)) {
      say("Nothing was asked.");
      drawShrink();
      return false;
    }
    shrinkAsking = true;
    enableShrink();
    try {
      const value = await call({ action: "shrink", ...body }, false);
      if (disposed) return false;
      shrink = value;
      return true;
    } catch (error) {
      if (!disposed) failure(error, "shrink");
      return false;
    } finally {
      shrinkAsking = false;
      if (!disposed) drawShrink();
    }
  }

  shrinkBox.addEventListener("toggle", () => { if (shrinkBox.open) readShrink(); });
  shrinkLater.addEventListener("click", async () => {
    const disks = shrinkChosen();
    if (!disks.length) return;
    if (await askShrink({ disks, restart: false }, storageShrinkConfirmText(shrink.disks, disks))) {
      say("Requested. The Windows guardian gives the space back the next time Agent Rocko closes.");
    }
  });
  shrinkNow.addEventListener("click", async () => {
    const disks = shrinkChosen();
    if (!disks.length || !shutdown) return;
    if (!(await askShrink({ disks, restart: true }, storageShrinkConfirmText(shrink.disks, disks, { restart: true, now: true })))) return;
    say("Requested. If you do not close Agent Rocko now, the space is given back the next time it closes; Cancel withdraws the request.");
    shutdown();
  });
  cancelShrink.addEventListener("click", async () => {
    if (await askShrink({ cancel: true }, null)) say("The request was withdrawn.");
  });
  automaticBox.addEventListener("change", async () => {
    const on = automaticBox.checked;
    const words = on ? `Give disk space back to Windows by itself when Agent Rocko closes and enough can come back to be worth the wait?\n${typeof shrink?.facts === "string" ? shrink.facts : SHRINK_WARNINGS}` : null;
    if (await askShrink({ automatic: on ? "on" : "off" }, words)) {
      say(on ? "Asked the Windows guardian to give space back by itself at close when it is worth the wait." : "Asked the Windows guardian to stop giving space back by itself.");
    }
  });

  check.addEventListener("click", () => start({ action: "inventory" }, "Checking storage…"));
  measureAgain.addEventListener("click", () => {
    sizePolls = 0;
    start({ action: "inventory", refresh_sizes: true }, "Checking storage and measuring the measured-only folders again…");
  });
  preview.addEventListener("click", () => {
    if (mode === "older" && !(days !== "" && Number.isSafeInteger(Number(days)) && Number(days) >= 0 && Number(days) <= 36500)) return say("Older than: 0–36500 days.");
    plan = null; applied = null; drawPlan(); drawApplied();
    start({ action: "plan", categories: chosen(), limits: limits() }, "Making the preview…");
  });
  clean.addEventListener("click", () => {
    if (!plan || plan.total_count === 0) return;
    if (!confirm(storageConfirmText(plan))) return say("Nothing was cleaned.");
    start({ action: "apply", plan_id: plan.plan_id, review_sha256: plan.review_sha256 }, "Cleaning…");
  });

  (async () => {
    try {
      status = await call({ action: "status" }, true);
      if (disposed) return;
      shrinkBox.hidden = linuxHost();
      if (status?.schema_version !== 1 || !Array.isArray(status.categories)) throw new Error("The storage status is invalid.");
      folderSizes = status.folder_sizes ?? null;
      if (status.last_inventory) { inventory = status.last_inventory; drawInventory(); followSizes(); }
      if (status.last_apply) { applied = status.last_apply; drawApplied(); }
      drawLastRun();
      if (harness) drawKeep();
      drawCategories();
      // Rework 3 (finding 4): a run already going (from this page earlier, another tab or Rocko) is followed as if it
      // had started here, so the buttons come back when it ends; dispose() stops the polling.
      if (status.running && !running) {
        say(status.running.action === "keeper" ? "The automatic cleanup is running; this page follows it."
          : `A storage ${status.running.action} is going on; this page follows it.`);
        running = { action: status.running.action, run: status.running.run };
        polls = 0;
        enable();
        poll();
      }
    } catch (error) {
      if (disposed) return;
      status = null;
      failure(error, "status");
      enable();
    }
  })();
  readKeep();
  drawKeep();
  enable();
  return {
    element: root,
    dispose() { disposed = true; if (timer) clearTimer(timer); if (sizeTimer) clearTimer(sizeTimer); }
  };
}
