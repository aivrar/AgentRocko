"use strict";

/** User-set persistent budgets are separate from one-time cleanup targets. */
export function createArtifactBudgetPanel(element, application) {
  const panel = element("details", "media-batch-panel");
  panel.append(element("summary", "", "Saved media budgets"));
  const body = element("div", "media-batch-body"); panel.append(body);
  body.append(element("p", "media-preview-note", "Limit saved artifacts and active imports across the library. A full budget blocks new imports; it never deletes saved work. Model installations, private engine caches and audit databases keep their own storage policies. Leave a limit blank for no cap."));
  const feedback = element("p", "media-preview-note"); feedback.setAttribute("role", "status");
  const usage = element("p", "media-preview-note");
  const controls = element("div", "media-curation-editor"); controls.hidden = true;
  const fields = new Map();
  for (const [key, title] of [["total_bytes", "Total limit (GiB)"], ["minimum_free_bytes", "Free-space reserve (GiB)"],
    ["image", "Images (GiB)"], ["audio", "Audio (GiB)"], ["video", "Video (GiB)"],
    ["browser", "Browser images (GiB)"], ["exports", "Exports (GiB)"], ["other", "Other artifacts (GiB)"]]) {
    const label = element("label", "creator-field", title), input = element("input", "creator-input");
    input.type = "number"; input.min = 0; input.step = "any"; input.setAttribute("aria-label", title);
    label.append(input); controls.append(label); fields.set(key, input);
  }
  const inspect = element("button", "button secondary", "Inspect budgets"); inspect.type = "button";
  const save = element("button", "button primary", "Save budgets"); save.type = "button"; save.hidden = true;
  const actions = element("div", "media-destination-actions"); actions.append(inspect, save);
  body.append(actions, usage, controls, feedback);
  let plan = null, pending = false;
  function accept(value) {
    if (value?.schema_version !== 1 || value.scope !== "saved_artifacts_and_imports" || value.automatic_deletion !== false ||
        !/^[a-f0-9]{64}$/.test(value.policy_sha256) || !value.policy?.categories) throw new Error("Storage policy response is invalid.");
    plan = value;
    for (const [key, input] of fields) {
      const amount = key in value.policy ? value.policy[key] : value.policy.categories[key];
      if (amount !== null && (!Number.isSafeInteger(amount) || amount < 0)) throw new Error("Storage policy amount is invalid.");
      input.value = amount === null ? "" : String(amount / 1073741824);
    }
    const sum = values => Object.values(values).reduce((total, amount) => {
      if (!Number.isSafeInteger(amount) || amount < 0) throw new Error("Storage accounting is invalid.");
      return total + amount;
    }, 0);
    usage.textContent = `${(sum(value.used_bytes) / 1073741824).toFixed(2)} GiB saved · ${(sum(value.reserved_bytes) / 1073741824).toFixed(2)} GiB reserved for imports · ${(value.free_bytes / 1073741824).toFixed(2)} GiB free.${value.untracked_entries ? " Untracked import files require review before enabling limits." : ""}`;
    controls.hidden = save.hidden = false;
  }
  async function run(write) {
    if (pending || (write && !plan)) return;
    pending = true; inspect.disabled = save.disabled = true;
    feedback.textContent = write ? "Saving budgets…" : "Reading saved media and import reservations…";
    try {
      if (write) {
        const policy = {categories: {}};
        for (const [key, input] of fields) {
          if (input.validity && input.validity.badInput) throw new Error("Use positive limits, blank for no cap, and a nonnegative free-space reserve.");
          const amount = input.value.trim() === "" ? null : Math.round(Number(input.value) * 1073741824);
          if ((key === "minimum_free_bytes" && amount === null) || (amount !== null && (!Number.isSafeInteger(amount) || amount < 0 || (key !== "minimum_free_bytes" && amount === 0)))) throw new Error("Use positive limits, blank for no cap, and a nonnegative free-space reserve.");
          if (["total_bytes", "minimum_free_bytes"].includes(key)) policy[key] = amount;
          else policy.categories[key] = amount;
        }
        const value = await application.invoke("/artifacts/actions", {method: "POST", body: {action: "storage_budget_update", policy, expected_policy_sha256: plan.policy_sha256}});
        if (value.saved !== true) throw new Error("Budget save was not confirmed. Inspect again.");
        accept(value); feedback.textContent = "Budgets saved. Existing media and references are preserved.";
      } else {
        accept(await application.invoke("/artifacts/curation?action=storage_budget", {method: "GET"}));
        feedback.textContent = "Ready. Limits include active reservations; they cannot be set below existing usage.";
      }
    } catch (error) { feedback.textContent = error.message || "Storage budget request failed. Inspect again."; }
    finally { pending = false; inspect.disabled = save.disabled = false; }
  }
  inspect.addEventListener("click", () => run(false)); save.addEventListener("click", () => run(true));
  return panel;
}

/** The signed desktop host owns its browser cache; site data is preserved. */
export function createHostStoragePanel(element, host = globalThis.appStorage) {
  const panel = element("details", "media-batch-panel");
  panel.append(element("summary", "", "Desktop browser cache"));
  const body = element("div", "media-batch-body"); panel.append(body);
  body.append(element("p", "media-preview-note", "Clear cached web files through the desktop browser. Cookies, sign-ins, settings and local storage are preserved. The browser does not report reclaimable bytes."));
  const feedback = element("p", "media-preview-note"); feedback.setAttribute("role", "status");
  const review = element("button", "button secondary", "Review cache cleanup"); review.type = "button";
  const clear = element("button", "button danger", "Clear browser cache"); clear.type = "button"; clear.hidden = true;
  const actions = element("div", "media-destination-actions"); actions.append(review, clear); body.append(actions, feedback);
  let pending = false;
  async function run(action) {
    if (pending) return;
    pending = true; review.disabled = clear.disabled = true; feedback.textContent = "Checking browser cache…";
    let timeout;
    try {
      const result = await Promise.race([host(action), new Promise((_, reject) => {
        timeout = setTimeout(() => reject(new Error("Browser cleanup is taking longer than expected. Review again to check its status.")), 30000);
      })]);
      if (result?.category !== "webview-cache" || result.preserves_site_data !== true) throw new Error("Unexpected browser maintenance response.");
      if (action === "preview") {
        if (result.mutates !== false || typeof result.busy !== "boolean" || result.reclaimable_bytes !== null) throw new Error("Invalid cache review.");
        clear.hidden = result.busy;
        feedback.textContent = result.busy ? "Browser cleanup is already running." : "Ready. Cached web files will be cleared; site data stays in place.";
      } else {
        if (result.cleared !== true || result.freed_bytes !== null) throw new Error("Browser cleanup was not confirmed.");
        clear.hidden = true; feedback.textContent = "Browser cache cleared. Site data preserved.";
      }
    } catch (error) { clear.hidden = true; feedback.textContent = typeof error === "string" ? error : error.message; }
    finally { clearTimeout(timeout); pending = false; review.disabled = clear.disabled = false; }
  }
  if (typeof host !== "function") { review.disabled = true; feedback.textContent = "Available in the updated Windows desktop host."; }
  review.addEventListener("click", () => run("preview"));
  clear.addEventListener("click", () => { if (globalThis.confirm?.("Clear the desktop browser's cached web files? Sign-ins and settings are kept.")) run("clear-disk-cache"); });
  return panel;
}

export function createSpeechCachePanel(element, application) {
  const panel = element("details", "media-batch-panel");
  panel.append(element("summary", "", "Speech temporary files"));
  const body = element("div", "media-batch-body"); panel.append(body);
  body.append(element("p", "media-preview-note", "Review temporary and compiler caches while the Speech runtime is stopped. Models, voices, jobs, settings and logs are kept. Compiler caches are recreated on the next use."));
  const feedback = element("p", "media-preview-note"); feedback.setAttribute("role", "status");
  const review = element("button", "button secondary", "Review caches"); review.type = "button";
  const clear = element("button", "button danger", "Clear reviewed files"); clear.type = "button"; clear.hidden = true;
  const actions = element("div", "media-destination-actions"); actions.append(review, clear); body.append(actions, feedback);
  let plan = null, pending = false;
  async function run(remove) {
    if (pending || (remove && !plan)) return;
    const body = remove ? { action: "cache_clear", review_id: plan.review_id,
      confirmation: `clear-speech-cache:${plan.review_id}`, operation_id: `speech-cache-${crypto.randomUUID()}`,
      idempotency_key: crypto.randomUUID() } : { action: "cache_preview" };
    pending = true; review.disabled = clear.disabled = true; clear.hidden = true;
    feedback.textContent = remove ? "Clearing reviewed files…" : "Inspecting caches…";
    try {
      const reply = await application.invoke("/tts/actions", { method: "POST", body, timeoutMs: 120000 });
      const value = reply.upstream;
      if (value?.schema_version !== 1) throw new Error("Unexpected cache response.");
      if (!remove) {
        if (!/^[a-f0-9]{64}$/.test(value.review_id) || value.scan_complete !== true || value.mutates !== false ||
            value.requires_stopped_runtime !== true || !Number.isSafeInteger(value.files) || value.files < 0 ||
            !Number.isSafeInteger(value.reclaimable_bytes) || value.reclaimable_bytes < 0) throw new Error("Cache inspection is incomplete.");
        plan = value; clear.hidden = value.files === 0;
        feedback.textContent = `${value.files} temporary files · ${(value.reclaimable_bytes / 1048576).toFixed(1)} MB reclaimable. Other Speech data is protected.`;
      } else {
        if (![value.deleted_files, value.freed_bytes, value.failed_files].every(n => Number.isSafeInteger(n) && n >= 0) ||
            value.complete !== (value.failed_files === 0)) throw new Error("Cache cleanup was not confirmed.");
        plan = null;
        feedback.textContent = `Removed ${value.deleted_files} files (${(value.freed_bytes / 1048576).toFixed(1)} MB).${value.failed_files ? ` ${value.failed_files} changed or could not be removed; review again.` : ""}`;
      }
    } catch (error) { plan = null; feedback.textContent = error.message || "Cache cleanup was not confirmed. Review again."; }
    finally { pending = false; review.disabled = clear.disabled = false; }
  }
  review.addEventListener("click", () => run(false));
  clear.addEventListener("click", () => { if (globalThis.confirm?.("Remove only these reviewed Speech temporary files?")) run(true); });
  return panel;
}
