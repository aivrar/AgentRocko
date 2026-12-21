const ARTIFACT_ID = /^sha256:[0-9a-f]{64}$/;

function el(tag, text = "", className = "") {
  const node = document.createElement(tag);
  node.textContent = text;
  if (className) node.className = className;
  return node;
}

export function browserToolsDraft() {
  return { open: false, section: "", ref: "", artifacts: "", hosts: "", maxMiB: "8",
    researchOpen: false, researchQuery: "", researchProvider: "duckduckgo", researchFallback: "",
    researchMode: "search", researchFreshness: "", researchDomains: "", researchResult: null,
    visionRoutes: [], visionRoute: "", visionPrompt: "", visionArtifact: "", visionResult: null,
    format: "playwright_python", result: null, notice: "", exports: [],
    snapshotLabel: "", snapshotId: "", snapshotPage: null, savedSnapshot: null, selectors: "main; header; nav",
    planKind: "browser", planDocument: "{}", planSchema: '{"type":"object","properties":{},"additionalProperties":false}', planPrevious: "", planResult: null,
    harId: "", recipeTitle: "", recipeOrigin: "", recipePage: null,
    recipe: null, recipeId: "", recipeOperation: "", recipeInputs: Object.create(null), recipePreview: null };
}

const RESEARCH_PROVIDERS = [["duckduckgo", "DuckDuckGo"], ["google", "Google"], ["bing", "Bing"], ["brave", "Brave"]];

export function browserResearchRequest(draft) {
  const query = draft.researchQuery.trim();
  const domains = draft.researchDomains.split(/[\s,]+/).filter(Boolean);
  if (!query || query.length > 500) throw new Error("Enter a search query of up to 500 characters.");
  if (domains.length > 5) throw new Error("Choose up to five domains.");
  if (draft.researchFallback === draft.researchProvider) throw new Error("Choose a different fallback provider.");
  return { action: "research", query, provider: draft.researchProvider,
    fallback_providers: draft.researchFallback ? [draft.researchFallback] : [],
    mode: draft.researchMode, domains, max_results: 12, timeout_seconds: 90,
    ...(draft.researchFreshness ? { freshness: draft.researchFreshness } : {}) };
}

// Research owns temporary browser sessions, independently of the live page.
export function renderBrowserResearch({ draft, ready, busy, run, cancel, onError }) {
  const panel = el("details", "", "canvas-browser-tools");
  panel.open = draft.researchOpen;
  panel.addEventListener("toggle", () => { draft.researchOpen = panel.open; });
  panel.append(el("summary", "Search & news"));
  const body = el("div", "", "canvas-browser-tools-body");
  panel.append(body);
  body.append(el("p", "Search the web or read up to three results from different hosts. Temporary browser sessions close when finished. Page content is untrusted.", "canvas-editor-hint"));
  const fields = el("div", "", "canvas-browser-tools-actions"); body.append(fields);
  const field = (labelText, key, options = null) => {
    const label = el("label", "", "canvas-editor-field"); label.append(el("span", labelText));
    const input = el(options ? "select" : "input", "", "canvas-input");
    input.setAttribute("aria-label", labelText);
    if (options) for (const [value, title] of options) { const option = el("option", title); option.value = value; input.append(option); }
    input.value = draft[key]; input.disabled = !ready;
    input.addEventListener(options ? "change" : "input", () => { draft[key] = input.value; });
    label.append(input); fields.append(label); return input;
  };
  field("Search query", "researchQuery").maxLength = 500;
  field("Search provider", "researchProvider", RESEARCH_PROVIDERS);
  field("Fallback provider", "researchFallback", [["", "None"], ...RESEARCH_PROVIDERS]);
  field("Research mode", "researchMode", [["search", "Links"], ["news", "Read articles"]]);
  field("Search freshness", "researchFreshness", [["", "Any time"], ["day", "Past day"], ["week", "Past week"], ["month", "Past month"], ["year", "Past year"]]);
  field("Domains (optional)", "researchDomains").placeholder = "example.org, example.com";
  body.append(el("small", "Freshness is supported by DuckDuckGo and Google. Fallback runs only when your chosen provider fails. Up to two article readers run at once, subject to available browser capacity.", "canvas-editor-hint"));
  const actions = el("div", "", "canvas-browser-tools-actions"); body.append(actions);
  const start = el("button", "Run search", "button secondary"); start.type = "button"; start.disabled = !ready;
  start.addEventListener("click", () => {
    try { Promise.resolve(run(browserResearchRequest(draft), "Research")).catch(onError); }
    catch (error) { onError(error); }
  });
  actions.append(start);
  if (busy) {
    const stop = el("button", "Cancel research", "button secondary"); stop.type = "button";
    stop.addEventListener("click", cancel); actions.append(stop);
    const status = el("p", "Searching and reading sources...", "canvas-notice canvas-browser-progress");
    status.setAttribute("role", "status"); status.prepend(el("span", "", "activity-indicator")); body.append(status);
  }
  const result = draft.researchResult;
  if (result) {
    body.append(el("p", result.blocked ? result.blocked_reason : `Links: ${result.result_count}. Articles read: ${result.extracted_count}.`, result.blocked ? "inline-error" : "canvas-notice"));
    if (!result.freshness_applied) body.append(el("p", "The provider used does not support the selected freshness filter.", "canvas-notice warning"));
    if (result.results_truncated) body.append(el("p", "Some links were omitted to keep the evidence within its size limit.", "canvas-editor-hint"));
    for (const attempt of result.attempts || []) body.append(el("p", `${attempt.provider}: ${attempt.error || "complete"}`, attempt.status === "failed" ? "canvas-notice warning" : "canvas-editor-hint"));
    const links = el("ul");
    for (const row of result.results || []) {
      const li = el("li"); const link = el("a", row.title);
      // Responses are untrusted even when the backend has checked them.
      let url; try { url = new URL(row.url); } catch { continue; }
      if (!["https:", "http:"].includes(url.protocol) || url.username || url.password) continue;
      link.href = url.href; link.target = "_blank"; link.rel = "noopener noreferrer"; li.append(link); links.append(li);
    }
    body.append(links);
    for (const article of result.articles || []) {
      const details = el("details"); details.append(el("summary", `${article.title} - ${article.status}`));
      details.append(el("p", article.url, "canvas-editor-hint"));
      details.append(el("p", article.error || article.text, article.status === "failed" ? "inline-error" : ""));
      if (article.truncated) details.append(el("small", "Only the captured portion is shown.", "canvas-editor-hint"));
      body.append(details);
    }
  }
  return panel;
}

export function browserFileRequest(action, draft) {
  if (!draft.ref) throw new Error("Choose a current page element first.");
  if (action === "upload") {
    const ids = draft.artifacts.trim().split(/[\s,]+/).filter(Boolean);
    if (!ids.length || ids.length > 4 || new Set(ids).size !== ids.length || ids.some(id => !ARTIFACT_ID.test(id))) {
      throw new Error("Enter 1–4 distinct artifact IDs from Media or Canvas.");
    }
    return { action, ref: draft.ref, artifact_ids: ids, confirm: true };
  }
  if (action !== "download") throw new Error("Unknown browser file action.");
  const maxMiB = Number(draft.maxMiB);
  if (!Number.isInteger(maxMiB) || maxMiB < 1 || maxMiB > 32) throw new Error("Download limit must be 1–32 MiB.");
  return { action, ref: draft.ref, max_bytes: maxMiB * 1024 * 1024, confirm: true };
}

// The parent owns requests, cancellation and session lifetime. This view keeps
// only drafts and bounded receipts so redrawing never replays a browser action.
export function renderBrowserTools({ draft, ready, snapshot, run, onError, artifactPath, onSave, canSave, redraw = () => {} }) {
  const panel = el("details", "", "canvas-browser-tools");
  panel.open = draft.open;
  panel.addEventListener("toggle", () => { draft.open = panel.open; });
  panel.append(el("summary", "Browser tools"));
  const groups = el("div", "", "canvas-browser-tools-body");
  panel.append(groups);
  const section = (key, title) => {
    const part = el("details");
    part.open = draft.section === key;
    part.addEventListener("toggle", () => { if (part.open) draft.section = key; else if (draft.section === key) draft.section = ""; });
    part.append(el("summary", title));
    groups.append(part);
    return part;
  };
  const actions = parent => { const row = el("div", "", "canvas-browser-tools-actions"); parent.append(row); return row; };
  const action = (parent, label, body) => {
    const control = el("button", label, "button secondary");
    control.type = "button";
    control.disabled = !ready;
    control.addEventListener("click", () => {
      try { Promise.resolve(run(typeof body === "function" ? body() : body, label)).catch(onError); }
      catch (error) { onError(error); }
    });
    parent.append(control);
    return control;
  };
  const field = (parent, title, key, options = null) => {
    const label = el("label", "", "canvas-editor-field");
    label.append(el("span", title));
    const control = el(options ? "select" : "input", "", "canvas-input");
    control.setAttribute("aria-label", title);
    if (options) for (const [value, text] of options) {
      const option = el("option", text); option.value = value; control.append(option);
    }
    control.value = draft[key];
    control.disabled = !ready;
    control.addEventListener(options ? "change" : "input", () => { draft[key] = control.value; });
    label.append(control); parent.append(label);
    return control;
  };

  const vision = section("vision", "Image analysis");
  vision.append(el("p", "Use a loaded model with a verified vision projector. Describe an image, read its text or locate a target on the live page. Image detail adapts to the model's context. Analysis never clicks automatically.", "canvas-editor-hint"));
  action(actions(vision), "Refresh vision models", { action: "vision.routes" });
  const route = field(vision, "Vision model", "visionRoute", [["", "Choose a loaded vision model"],
    ...draft.visionRoutes.map(item => [item.route_ref, `${item.model} · ${item.context_tokens} context`])]);
  const prompt = field(vision, "Visual question or target", "visionPrompt"); prompt.maxLength = 2048;
  const image = field(vision, "Image artifact (optional)", "visionArtifact");
  image.placeholder = "Leave empty to analyse the live page";
  for (const control of [route, prompt, image]) control.addEventListener(control === route ? "change" : "input", () => {
    draft.visionResult = null;
    click.disabled = true;
  });
  const request = actionName => {
    if (!draft.visionRoute || !draft.visionPrompt.trim()) throw new Error("Choose a vision model and enter a visual question or target.");
    if (actionName === "vision.describe" && draft.visionArtifact && !ARTIFACT_ID.test(draft.visionArtifact.trim())) throw new Error("Choose a valid image artifact ID.");
    return { action: actionName, route_ref: draft.visionRoute, prompt: draft.visionPrompt,
      ...(actionName === "vision.describe" && draft.visionArtifact ? { artifact_id: draft.visionArtifact.trim() } : {}) };
  };
  const analyse = actions(vision);
  action(analyse, "Describe / read text", () => request("vision.describe"));
  action(analyse, "Locate on page", () => request("vision.locate"));
  const located = draft.visionResult;
  if (located) {
    vision.append(el("pre", located.content, "canvas-browser-journal"));
    if (located.found === true) vision.append(el("p", `Located at (${located.x}, ${located.y}). Clicking requires the screen to remain unchanged; points expire after two minutes.`, "canvas-editor-hint"));
    if (located.found === false) vision.append(el("p", "The target was not clearly located. Try a more specific description.", "canvas-editor-hint"));
  }
  const click = action(actions(vision), "Click located point", () => {
    if (!draft.visionResult?.grounding_id) throw new Error("Locate a target on the current page first.");
    return { action: "vision.click", grounding_id: draft.visionResult.grounding_id, confirm: true };
  });
  click.disabled = !ready || !located?.grounding_id;

  const files = section("files", "Files");
  const refs = (snapshot?.nodes || []).filter(node => node.kind === "interactive" && !node.disabled);
  if (!refs.some(node => node.ref === draft.ref)) draft.ref = "";
  field(files, "Page element", "ref", [["", "Choose a file input or download link"],
    ...refs.map(node => [node.ref, `${node.name || node.role || "Unnamed"} · ${node.ref}`])]);
  field(files, "Artifact IDs to upload", "artifacts").placeholder = "sha256:… (up to 4, separated by spaces)";
  files.append(el("small", "Uploads send existing artifacts to the selected file input. Maximum 32 MiB in total.", "canvas-editor-hint"));
  action(actions(files), "Upload files", () => browserFileRequest("upload", draft));
  const limit = field(files, "Download limit (MiB)", "maxMiB");
  limit.type = "number"; limit.min = "1"; limit.max = "32"; limit.step = "1";
  action(actions(files), "Download file", () => browserFileRequest("download", draft));

  const recordings = section("recordings", "Recording & export");
  recordings.append(el("p", "HAR saves request timing and status. Trace saves browser action timing for up to 60 seconds. Exports omit headers, cookies, bodies and entered values; URL paths remain.", "canvas-editor-hint"));
  const capture = actions(recordings);
  for (const [label, name] of [["Start HAR", "har.start"], ["Save HAR", "har.export"], ["Start trace", "trace.start"], ["Save trace", "trace.export"]]) {
    action(capture, label, { action: name });
  }
  field(recordings, "Script format", "format", [["playwright_python", "Playwright · Python"], ["playwright_js", "Playwright · JavaScript"], ["gherkin", "Gherkin"]]);
  action(actions(recordings), "Export actions", () => ({ action: "codegen.export", format: draft.format }));
  recordings.append(el("small", "Exported scripts are saved for review; Rocko does not run them automatically.", "canvas-editor-hint"));

  const history = section("snapshots", "Saved page observations");
  history.append(el("p", "Save page text and structure for later comparison. Input values, URL queries and click references are omitted. Opening an observation does not restore or change the live page.", "canvas-editor-hint"));
  field(history, "Observation label", "snapshotLabel").maxLength = 96;
  const historyActions = actions(history);
  action(historyActions, "Save observation", () => ({ action: "snapshot.save", label: draft.snapshotLabel, include_text: true }));
  action(historyActions, "Browse observations", { action: "snapshot.list" });
  field(history, "Observation artifact", "snapshotId").placeholder = "sha256:…";
  action(actions(history), "Open observation", () => ({ action: "snapshot.load", artifact_id: draft.snapshotId }));
  if (draft.snapshotPage) {
    if (!draft.snapshotPage.snapshots.length) history.append(el("p", "No observations on this page.", "canvas-notice"));
    for (const item of draft.snapshotPage.snapshots) action(actions(history), item.label, { action: "snapshot.load", artifact_id: item.artifact_id });
    if (draft.snapshotPage.next_cursor) action(actions(history), "More observations", { action: "snapshot.list", after_artifact_id: draft.snapshotPage.next_cursor });
  }
  if (draft.savedSnapshot) history.append(el("pre", JSON.stringify(draft.savedSnapshot, null, 2), "canvas-browser-journal"));

  const recipes = section("recipes", "Saved web recipes");
  recipes.append(el("p", "Create a reusable request outline from a saved HAR. Captured parameter values are removed. Preview a recipe before using its URL in the browser.", "canvas-editor-hint"));
  field(recipes, "HAR artifact", "harId").placeholder = "Save HAR above, or enter its sha256:… ID";
  field(recipes, "Recipe name", "recipeTitle").maxLength = 96;
  field(recipes, "Site origin", "recipeOrigin").placeholder = "https://example.com";
  const recipeActions = actions(recipes);
  action(recipeActions, "Save recipe", () => ({ action: "recipe.derive", har_artifact_id: draft.harId, title: draft.recipeTitle, origin: draft.recipeOrigin }));
  action(recipeActions, "Browse recipes", { action: "recipe.list" });
  if (draft.recipePage) {
    if (!draft.recipePage.recipes.length) recipes.append(el("p", "No recipes on this page.", "canvas-notice"));
    for (const entry of draft.recipePage.recipes) {
      action(actions(recipes), `${entry.title} · ${entry.origin}`, { action: "recipe.get", artifact_id: entry.artifact_id });
    }
    if (draft.recipePage.next_cursor) action(actions(recipes), "Next page", { action: "recipe.list", after_artifact_id: draft.recipePage.next_cursor });
  }
  if (draft.recipe) {
    recipes.append(el("h4", draft.recipe.title));
    if (draft.recipe.omitted_operations) recipes.append(el("p", `${draft.recipe.omitted_operations} requests omitted at the 64-operation limit. Use a shorter capture to include them.`, "canvas-notice"));
    const choose = field(recipes, "Request", "recipeOperation", draft.recipe.operations.map(op => [op.id, `${op.method} ${op.path}`]));
    choose.addEventListener("change", () => { draft.recipeInputs = Object.create(null); draft.recipePreview = null; redraw(); });
    const selected = draft.recipe.operations.find(op => op.id === draft.recipeOperation);
    if (selected?.sensitive_query) recipes.append(el("p", "This request requires credentials. Use a separately authorized browser workflow.", "canvas-notice"));
    else if (selected) {
      const readRecipeInput = (name) => (draft.recipeInputs && Object.hasOwn(draft.recipeInputs, name) ? draft.recipeInputs[name] : "");
      for (const name of selected.query_names) {
        const label = el("label", "", "canvas-editor-field");
        label.append(el("span", `Parameter · ${name}`));
        const control = el("input", "", "canvas-input");
        control.setAttribute("aria-label", `Parameter · ${name}`);
        control.maxLength = 512; control.value = readRecipeInput(name); control.disabled = !ready;
        control.addEventListener("input", () => {
          if (!draft.recipeInputs || Object.getPrototypeOf(draft.recipeInputs) !== null) {
            draft.recipeInputs = Object.assign(Object.create(null), draft.recipeInputs || {});
          }
          Object.defineProperty(draft.recipeInputs, name, { value: control.value, writable: true, enumerable: true, configurable: true });
          draft.recipePreview = null;
          recipes.querySelector('[aria-label="Reviewed request URL"]')?.remove();
        });
        label.append(control); recipes.append(label);
      }
      action(actions(recipes), "Preview request", () => ({ action: "recipe.preview", artifact_id: draft.recipeId,
        operation_id: selected.id, inputs: Object.fromEntries(selected.query_names.map(name => [name, readRecipeInput(name)])) }));
    }
    if (draft.recipePreview) {
      const preview = el("textarea", "", "canvas-input"); preview.readOnly = true; preview.rows = 3;
      preview.setAttribute("aria-label", "Reviewed request URL"); preview.value = draft.recipePreview.url;
      recipes.append(preview, el("p", draft.recipePreview.note, "canvas-editor-hint"));
    }
  }

  const diagnostic = section("diagnostics", "Diagnostics & request blocking");
  const journal = actions(diagnostic);
  action(journal, "Read journal", { action: "journal" });
  action(journal, "Clear journal", { action: "journal.clear" });
  field(diagnostic, "Layout selectors", "selectors").placeholder = "main; header; .panel";
  diagnostic.append(el("small", "Up to 12 CSS selectors separated by semicolons. Returns sizes, positions and layout styles for up to four matches each.", "canvas-editor-hint"));
  action(actions(diagnostic), "Inspect layout", () => ({ action: "layout.inspect", selectors: draft.selectors.split(/[;\n]+/).map(value => value.trim()).filter(Boolean), max_matches: 4 }));
  field(diagnostic, "Blocked hosts", "hosts").placeholder = "ads.example.com, *.tracker.example.com";
  diagnostic.append(el("small", "Up to 32 host names, separated by commas or spaces. An empty list removes these blocks. Navigation policy still applies.", "canvas-editor-hint"));
  action(actions(diagnostic), "Apply blocks", () => ({ action: "route.set", block_hosts: draft.hosts.trim().split(/[\s,]+/).filter(Boolean) }));

  const plans = section("plans", "Plan validation");
  plans.append(el("p", "Check a draft against a closed JSON schema or compare it with an earlier draft. These checks do not navigate, click, publish or grant approval.", "canvas-editor-hint"));
  const planKind = field(plans, "Plan kind", "planKind", [["browser", "Browser actions"], ["canvas", "Canvas manifest"]]);
  planKind.addEventListener("change", () => { draft.planResult = null; plans.querySelector("pre")?.remove(); });
  for (const [title, key] of [["Plan JSON", "planDocument"], ["Schema JSON", "planSchema"], ["Previous plan JSON (optional)", "planPrevious"]]) {
    const label = el("label", "", "canvas-editor-field"); label.append(el("span", title));
    const input = el("textarea", "", "canvas-input"); input.rows = 4; input.maxLength = 131072;
    input.value = draft[key]; input.disabled = !ready; input.setAttribute("aria-label", title);
    input.addEventListener("input", () => { draft[key] = input.value; draft.planResult = null; plans.querySelector("pre")?.remove(); });
    label.append(input); plans.append(label);
  }
  const planRequest = preview => ({ action: `${draft.planKind === "canvas" ? "manifest" : "plan"}.${preview ? "preview" : "compile"}`, document: JSON.parse(draft.planDocument),
    schema: JSON.parse(draft.planSchema), ...(preview && draft.planPrevious.trim() ? { previous: JSON.parse(draft.planPrevious) } : {}) });
  const planActions = actions(plans);
  action(planActions, "Validate plan", () => planRequest(false));
  action(planActions, "Compare plan", () => planRequest(true));
  if (draft.planResult) plans.append(el("pre", JSON.stringify(draft.planResult, null, 2), "canvas-browser-journal"));

  if (draft.notice) { const notice = el("p", draft.notice, "canvas-notice"); notice.setAttribute("role", "status"); groups.append(notice); }
  if (draft.result?.entries || draft.result?.results) {
    const entries = el("pre", JSON.stringify(draft.result, null, 2), "canvas-browser-journal");
    groups.append(entries);
  }
  for (const saved of draft.exports) {
    const row = actions(groups);
    const link = el("a", saved.label, "button secondary");
    link.href = artifactPath(saved.id); link.download = saved.filename;
    row.append(link);
    const save = el("button", "Add to Canvas", "button secondary");
    save.type = "button"; save.disabled = !canSave;
    save.addEventListener("click", () => onSave(saved));
    row.append(save);
  }
  return panel;
}
