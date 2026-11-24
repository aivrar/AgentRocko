"use strict";

/** Provider jobs outlive this view. Poll only while it is visible and open. */
export function createHostedMediaPanel(element, application, {selectedArtifact = () => null, onSaved = () => {}} = {}) {
  const root = element("details", "media-batch-panel hosted-media-panel");
  root.append(element("summary", "", "Hosted image & video"));
  const body = element("div", "media-batch-body"); root.append(body);
  body.append(element("p", "media-preview-note", "Generate with a saved OpenAI or xAI API key. Provider charges are separate from CLI subscriptions. Outputs are saved to the Media Library."));
  const grid = element("div", "hosted-media-fields"); body.append(grid);
  const fields = new Map();
  const field = (name, title, tag = "select") => {
    const label = element("label", "creator-field", title);
    const control = element(tag, "creator-input"); control.setAttribute("aria-label", title);
    label.append(control); grid.append(label); fields.set(name, {label, control}); return control;
  };
  const provider = field("provider", "Provider"), kind = field("kind", "Media type");
  const model = field("model", "Model"), mode = field("mode", "Mode"), credential = field("credential", "API key");
  function options(control, values, selected) {
    control.replaceChildren(...values.map(value => {
      const row = typeof value === "string" ? {id: value, title: value.replaceAll("_", " ")} : value;
      const option = element("option", "", row.title); option.value = row.id; return option;
    }));
    control.value = values.some(row => (row.id ?? row) === selected) ? selected : (values[0]?.id ?? values[0] ?? "");
  }
  options(kind, [{id: "image", title: "Image"}, {id: "video", title: "Video"}], "image");
  const prompt = field("prompt", "Prompt", "textarea"); prompt.maxLength = 8000; prompt.rows = 3;
  fields.get("prompt").label.className += " hosted-media-full-row";
  const sources = field("sources", "Source artifact IDs", "textarea"); sources.rows = 2; sources.maxLength = 1200;
  fields.get("sources").label.className += " hosted-media-full-row";
  const sourceHelp = element("small", "creator-field-help"); fields.get("sources").label.append(sourceHelp);
  const addSource = element("button", "button secondary", "Use selected media"); addSource.type = "button";
  fields.get("sources").label.append(addSource);
  const settingBox = element("div", "hosted-media-fields"); body.append(settingBox);
  const timeout = field("timeout", "Wait limit (seconds)", "input"); timeout.type = "number"; timeout.min = 60; timeout.max = 3600; timeout.value = 1200;
  const billingLabel = element("label", "hosted-media-billing");
  const billing = element("input"); billing.type = "checkbox"; billing.setAttribute("aria-label", "Allow provider charges");
  billingLabel.append(billing, element("span", "", "Allow provider charges for this request")); body.append(billingLabel);
  const actions = element("div", "media-destination-actions"); body.append(actions);
  const generate = element("button", "button primary", "Generate"); generate.type = "button";
  const refresh = element("button", "button secondary", "Refresh keys & jobs"); refresh.type = "button";
  actions.append(generate, refresh);
  const feedback = element("p", "media-preview-note"); feedback.setAttribute("role", "status"); body.append(feedback);
  const jobs = element("div", "hosted-media-jobs"); body.append(jobs);
  let capabilities = null, definitions = {}, settings = new Map(), visible = true, disposed = false;
  let busy = false, timer = null, loading = false, controller = null, epoch = 0;
  let retryKey = null, retryBody = null;
  let lastOperation = null;
  let announced = new Set();
  const active = job => ["queued", "running", "importing"].includes(job.state);
  const enabled = () => visible && !disposed && root.open;
  const call = (payload, signal) => application.invoke("/media/hosted", {method: "POST", body: payload, signal});

  function configure(resetModel = false) {
    if (!capabilities) return;
    const info = capabilities.providers.find(row => row.id === provider.value);
    const caps = info?.[kind.value];
    const available = caps && caps.available !== false;
    const keys = capabilities.credentials.filter(row => row.provider === provider.value);
    options(credential, keys.map(row => ({id: row.credential_ref, title: row.nickname})), credential.value);
    if (!available) {
      options(model, []); options(mode, []); settingBox.replaceChildren(); settings.clear();
      feedback.textContent = caps?.reason || "This provider does not support the selected media type.";
      generate.disabled = true; return;
    }
    options(model, caps.models, resetModel ? caps.default_model : model.value);
    options(mode, caps.model_modes?.[model.value] || caps.modes, mode.value);
    definitions = {...caps.settings, ...caps.model_settings?.[model.value], ...caps.mode_settings?.[mode.value]};
    const allowed = caps.mode_setting_keys?.[mode.value];
    if (allowed) definitions = Object.fromEntries(Object.entries(definitions).filter(([key]) => allowed.includes(key)));
    settingBox.replaceChildren(); settings = new Map();
    const titles = {count: "Images", size: "Size", quality: "Quality", output_format: "Format", aspect_ratio: "Aspect ratio", resolution: "Resolution", duration: "Duration (seconds)"};
    for (const [name, spec] of Object.entries(definitions)) {
      const label = element("label", "creator-field", titles[name] || name);
      const control = element(spec.type === "choice" ? "select" : "input", "creator-input");
      control.setAttribute("aria-label", titles[name] || name);
      if (spec.type === "choice") options(control, spec.values, spec.default);
      else { control.type = "number"; control.min = spec.minimum; control.max = spec.maximum; control.step = 1; control.value = spec.default; }
      label.append(control); settingBox.append(label); settings.set(name, control);
    }
    settingBox.append(fields.get("timeout").label);
    const usesSources = mode.value !== "generate";
    fields.get("sources").label.hidden = !usesSources;
    sourceHelp.textContent = kind.value === "video" && ["edit", "extend"].includes(mode.value)
      ? (mode.value === "edit" ? "One MP4, up to 8.7 seconds. Output keeps source size, up to 720p." : "One MP4, 2–15 seconds. Duration adds to its end; source size is kept, up to 720p.")
      : "One saved artifact ID per line. Select media in the library, then add it here.";
    generate.disabled = busy || !capabilities.available || !credential.value;
    feedback.textContent = !capabilities.available ? "Hosted job supervision is unavailable."
      : !credential.value ? `Save a ${info.title} API key in Models → Connections, using ${info.base_url}, then refresh this panel.` : "Ready. Review the settings and allow provider charges before generating.";
  }
  provider.addEventListener("change", () => configure(true)); kind.addEventListener("change", () => configure(true));
  model.addEventListener("change", () => configure()); mode.addEventListener("change", () => configure());
  addSource.addEventListener("click", () => {
    const ident = selectedArtifact();
    if (!/^sha256:[a-f0-9]{64}$/.test(ident || "")) { feedback.textContent = "Select a saved image or video in the library first."; return; }
    const ids = sources.value.split(/\s+/).filter(Boolean); if (!ids.includes(ident)) ids.push(ident);
    sources.value = ids.join("\n");
  });

  function drawJobs(rows) {
    jobs.replaceChildren();
    let newlySaved = false;
    const retained = new Set(rows.map(job => job.operation_id));
    announced = new Set([...announced].filter(ident => retained.has(ident)));
    if (!rows.length) jobs.append(element("p", "media-preview-note", "No hosted jobs yet."));
    for (const job of [...rows].sort((a, b) => b.created_at_ns - a.created_at_ns)) {
      if (job.operation_id === lastOperation && !busy) feedback.textContent = job.message;
      const card = element("article", "hosted-media-job");
      card.append(element("strong", "", `${job.request.provider} · ${job.request.model}`),
        element("p", "", `${(active(job) ? job.phase : job.state).replaceAll("_", " ")} · ${job.message}`),
        element("small", "media-preview-note", job.operation_id));
      if (job.remote_request_id) card.append(element("p", "media-preview-note", `Provider request: ${job.remote_request_id}`));
      if (job.remote_cleanup_pending) card.append(element("p", "media-preview-note", "Provider input cleanup was interrupted; uploaded inputs have a one-hour expiry."));
      const controls = element("div", "media-destination-actions"); card.append(controls);
      function button(title, action, extra = {}) {
        const control = element("button", "button secondary", title); control.type = "button";
        control.disabled = busy;
        control.addEventListener("click", () => mutate(async () => {
          if (action === "remove" && !globalThis.confirm?.("Remove this job's working files and history? Saved media stays in the library. Provider work already submitted may still run and incur charges.")) return;
          const result = await call({action, operation_id: job.operation_id, ...extra});
          if (action !== "remove") lastOperation = job.operation_id;
          if (action === "remove" && (result.removed !== true || result.saved_media_preserved !== true)) throw new Error("Job removal was not confirmed.");
          feedback.textContent = action === "remove" ? "Job removed. Saved media preserved." : result.operation.message;
        })); controls.append(control);
      }
      if (active(job)) button("Cancel waiting", "cancel");
      else {
        if (job.can_import) button("Retry saved import", "resume");
        else if (job.can_resume) button("Resume provider check", "resume");
        button("Remove job", "remove", {removal_token: job.removal_token});
      }
      if (job.artifact_ids.length) card.append(element("p", "media-preview-note", `${job.artifact_ids.length} saved output(s) in the Media Library.`));
      if (job.state === "completed" && !announced.has(job.operation_id)) { announced.add(job.operation_id); newlySaved = true; }
      jobs.append(card);
    }
    if (newlySaved) onSaved();
  }

  function schedule(rows) {
    clearTimeout(timer);
    if (enabled() && rows.some(active)) timer = setTimeout(() => refreshJobs(), 2000);
  }
  async function refreshJobs(withCapabilities = false) {
    if (!enabled() || loading || busy) return;
    loading = true; const current = ++epoch; controller = new AbortController();
    try {
      if (withCapabilities || !capabilities) {
        const value = await call({action: "capabilities"}, controller.signal);
        if (current !== epoch || !enabled()) return;
        if (value.schema_version !== 1 || !Array.isArray(value.providers) || !Array.isArray(value.credentials)) throw new Error("Hosted media capabilities are invalid.");
        capabilities = value; options(provider, value.providers.map(row => ({id: row.id, title: row.title})), provider.value); configure();
      }
      const result = await call({action: "list"}, controller.signal);
      if (current !== epoch || !enabled()) return;
      if (!Array.isArray(result.jobs) || result.jobs.length > 64) throw new Error("Hosted job list is invalid.");
      drawJobs(result.jobs); schedule(result.jobs);
    } catch (error) { if (current === epoch && enabled() && error.name !== "AbortError") feedback.textContent = error.message || "Hosted media could not be refreshed."; }
    finally { if (current === epoch) { loading = false; controller = null; } }
  }
  async function mutate(work) {
    if (busy || disposed) return;
    busy = true; generate.disabled = refresh.disabled = true; clearTimeout(timer);
    try { await work(); }
    catch (error) { if (!disposed) feedback.textContent = error.message || "Request not confirmed. Refresh before trying again."; }
    finally {
      busy = false; refresh.disabled = false;
      generate.disabled = !capabilities?.available || !credential.value || !model.value;
      if (enabled()) refreshJobs();
    }
  }
  generate.addEventListener("click", () => mutate(async () => {
    if (!billing.checked) throw new Error("Allow provider charges before generating.");
    if (!prompt.value.trim()) throw new Error("Enter a prompt.");
    const request = {provider: provider.value, kind: kind.value, model: model.value, mode: mode.value,
      credential_ref: credential.value, prompt: prompt.value, billing_confirmed: true,
      source_artifact_ids: mode.value === "generate" ? [] : sources.value.split(/\s+/).filter(Boolean),
      timeout_seconds: Number(timeout.value), settings: Object.fromEntries([...settings].map(([name, control]) =>
        [name, definitions[name].type === "integer" ? Number(control.value) : control.value]))};
    const serialized = JSON.stringify(request);
    if (retryBody !== serialized) { retryKey = crypto.randomUUID(); retryBody = serialized; }
    feedback.textContent = "Submitting once. Waiting for job confirmation…";
    const result = await call({action: "submit", request, idempotency_key: retryKey});
    if (!result.operation?.operation_id) throw new Error("Submission not confirmed. Retry unchanged settings to check the same request.");
    feedback.textContent = result.operation.message;
    lastOperation = result.operation.operation_id;
    retryBody = retryKey = null; billing.checked = false; generate.textContent = "Generate again";
  }));
  refresh.addEventListener("click", () => refreshJobs(true));
  function stopReads() { clearTimeout(timer); ++epoch; controller?.abort(); controller = null; loading = false; }
  root.addEventListener("toggle", () => { if (root.open) refreshJobs(); else stopReads(); });
  generate.disabled = true;
  return {element: root,
    suspend() { visible = false; stopReads(); },
    resume() { if (!disposed) { visible = true; refreshJobs(); } },
    dispose() { disposed = true; visible = false; stopReads(); }
  };
}
