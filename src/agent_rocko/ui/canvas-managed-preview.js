"use strict";
import {humanError,technicalErrorDetails} from './ui-states.js';

export const MANAGED_PREVIEW_MEDIA_TYPE = "application/vnd.agent-rocko.web-preview+json";
export function previewControlActions(node) {
  if(node.role==='main')return ['press'];
  if(['textbox','searchbox','spinbutton'].includes(node.role))return ['fill','press','click'];
  if(['checkbox','switch'].includes(node.role))return ['check','uncheck','click','press'];
  if(node.role==='radio')return ['check','click','press'];
  if(['combobox','listbox'].includes(node.role))return ['select_option','press','click'];
  return ['click','press'];
}

function el(tag, text = null, css = "") {
  const node = document.createElement(tag);
  if (text !== null) node.textContent = text;
  if (css) node.className = css;
  return node;
}

export function renderWebBundleHandoff({ draft, busy, inspect, publish, onError }) {
  const panel = el("details", null, "canvas-companion-add"); panel.open = draft.open;
  panel.addEventListener("toggle", () => { if (panel.isConnected) draft.open = panel.open; });
  panel.append(el("summary", "Add a playable app from a workspace copy"));
  const form = el("div", null, "canvas-companion-form");
  for (const [name, label, multiline] of [["label", "App name (optional)", false], ["experimentId", "App workspace copy ID", false],
    ["paths", "App files (one relative path per line)", true], ["entrypoint", "HTML entrypoint", false]]) {
    const field = el("label", label); const input = el(multiline ? "textarea" : "input");
    input.value = draft[name] || ""; input.maxLength = name === "label" ? 120 : multiline ? 8192 : 256;
    input.setAttribute("aria-label", label); input.disabled = busy;
    input.addEventListener("input", () => {
      draft[name] = input.value;
      if (name !== "label") { draft.files = null; save.disabled = true; }
    });
    field.append(input); form.append(field);
  }
  form.append(el("p", "Choose all required HTML, JS, CSS and media files. The preview can use only these files; outside network access is blocked. Limit: 32 files, 2 MiB each and 8 MiB total."));
  const check = el("button", "Inspect app files", "button secondary"); check.disabled = busy;
  const save = el("button", "Add app preview to Canvas", "button primary"); save.disabled = busy || !draft.files;
  check.addEventListener("click", () => Promise.resolve().then(inspect).catch(onError));
  save.addEventListener("click", () => Promise.resolve().then(publish).catch(onError));
  if (draft.files) form.append(el("p", `${draft.files.length} files inspected. Publication rechecks every hash.`));
  form.append(check, save); panel.append(form); return panel;
}

// Canvas and model calls share one server-side browser. Untrusted HTML never
// runs in AR's document. Watching uses transient frames, not durable artifacts.
export function previewProgressText(result,elapsedSeconds=0) {
  const stage=({starting_browser:'Starting the preview browser',opening_app:'Opening the saved app',ready:'Preparing the app controls'})[result?.stage]||'Starting the app preview';
  return `${stage}… ${Math.max(0,Math.floor(elapsedSeconds))}s. First use can take longer on slower drives.`;
}
export function createManagedPreview({ invoke, reportError }) {
  let current = null;
  let timer = null;
  let progressTimer = null;
  let controller = null;
  let suspended = false;

  function stopProgress() {
    clearInterval(progressTimer); progressTimer = null;
  }

  function stopWatching() {
    clearTimeout(timer); timer = null;
    stopProgress();
    controller?.abort(); controller = null;
  }

  function identity() {
    return { canvas_id: current.canvasId, artifact_id: current.artifactId,
      ...(current.previewId ? { preview_id: current.previewId } : {}) };
  }

  async function call(action, extra = {}, read = false, {timeoutMs=45000}={}) {
    const selected = current;
    const result = await invoke(read ? "/canvases/preview" : "/canvases/actions", {
      method: "POST", body: { action, ...identity(), ...extra }, timeoutMs,
      ...(action === "preview.open" ? {} : { signal: controller?.signal })
    });
    if (selected !== current || suspended) return null;
    if (result.canvas_id !== undefined && (result.canvas_id !== selected.canvasId || result.artifact_id !== selected.artifactId)) {
      throw new Error("Preview receipt crossed the selected Canvas bundle.");
    }
    return result;
  }

  function showFrame(frame) {
    if (!frame || !/^data:image\/png;base64,[A-Za-z0-9+/=]+$/.test(frame.frame || "")) return;
    current.image.src = frame.frame;
    current.image.hidden = false;
    if (frame.snapshot) current.snapshot = frame.snapshot;
  }

  function schedule() {
    clearTimeout(timer);
    if (suspended || !current || current.error) return;
    if (!current.previewId && current.lookups >= 90) {
      current.notice.textContent = "No running preview found. Open the saved app below to try it here.";
      current.panel.dataset.state = "closed";
      return;
    }
    timer = setTimeout(async () => {
      if (!current?.panel.isConnected || suspended) return;
      const selected = current;
      if (!current.busy && document.visibilityState !== "hidden") {
        try {
          if (!current.previewId) {
            current.lookups += 1;
            const saved = await call("preview.lookup", {}, true);
            if (selected !== current || suspended || current.busy) return;
            if (saved?.state === "ready" && typeof saved.preview_id === "string") {
              current.previewId = saved.preview_id;
              const frame = await call("preview.frame", {}, true);
              if (selected !== current || suspended) return;
              showFrame(frame); drawControls();
              current.notice.textContent = "Live · You and Rocko share this app. Focus the preview to use page hotkeys.";
              current.panel.dataset.state = "live";
            }
          } else {
            const frame = await call("preview.frame", {}, true);
            if (frame) showFrame(frame);
          }
        } catch (error) {
          if (selected === current && error?.name !== "AbortError") {
            current.error = humanError(error,{fallback:"Live preview refresh failed.",readOnly:true}).message;
            current.rawError = error;
            if (error?.status === 409) {
              current.previewId = null; current.snapshot = null; current.lookups = 90;
              current.image.hidden = true; current.image.removeAttribute("src");
              drawControls();
            }
            current.notice.textContent = current.error;
            current.panel.dataset.state = "error";
            drawControls();
            return; // Explicit Refresh retries; do not hammer a failed session.
          }
        }
      }
      schedule();
    }, current.previewId ? 3000 : 10000);
  }

  async function work(callback,{opening=false}={}) {
    if (suspended || current.busy) return;
    const selected = current;
    current.busy = true; current.error = null; current.rawError = null;
    current.notice.textContent = "Working in the shared preview…";
    current.panel.setAttribute("aria-busy", "true");
    current.panel.dataset.state = "working";
    drawControls();
    controller?.abort();
    controller = new AbortController();
    const started=Date.now();let progressBusy=false,completedNotice=null;
    current.openingDeadline=opening?started+120000:Infinity;
    stopProgress();
    progressTimer=opening?setInterval(async()=>{
      if(progressBusy||selected!==current||suspended||!selected.panel.isConnected)return;
      progressBusy=true;
      try {
        const status=await call('preview.lookup',{},true);
        if(selected===current&&!suspended&&selected.busy)
          selected.notice.textContent=previewProgressText(status,(Date.now()-started)/1000);
      } catch { /* The original request reports errors. Progress never repeats it. */ }
      finally {progressBusy=false;}
    },2000):null;
    if(opening)current.notice.textContent=previewProgressText(null,0);
    try { await callback(); }
    catch (error) {
      if(!opening && error?.code==='browser.stale_reference' && selected===current && !suspended) {
        try {
          await observe({deadline:Date.now()+30000});
          completedNotice='The app changed. Controls were refreshed; review the app before acting again.';
          current.rawError=error;
        } catch(refreshError) {
          if(selected===current&&!suspended) {
            current.rawError=refreshError;current.error=humanError(refreshError,{readOnly:true,fallback:'The app controls could not be refreshed.'}).message;
            reportError('Refresh app controls',refreshError);
          }
        }
      } else if(opening && selected===current && !suspended &&
          (error?.code==='ui.request_timeout'||error?.status===408)) {
        try { await reconnectOpening(selected,started+120000); }
        catch(recoveryError) {
          if(selected===current&&!suspended) {
            current.rawError=recoveryError;
            current.error=humanError(recoveryError,{fallback:'The preview could not be confirmed. Check its status before opening it again.'}).message;
            reportError('Canvas preview recovery',recoveryError);
          }
        }
      } else
      if (selected === current && error?.name !== "AbortError") {
        current.error = humanError(error,{fallback:"The preview action could not be completed."}).message;
        current.rawError = error;
        if (error?.status === 409) {
          current.previewId = null; current.snapshot = null; current.lookups = 90;
          current.image.hidden = true; current.image.removeAttribute("src");
        }
        reportError("Canvas app preview", error);
      }
    } finally {
      stopProgress();
      if (selected !== current) return;
      current.busy = false;
      current.panel.setAttribute("aria-busy", "false");
      current.notice.textContent = current.error || completedNotice || (current.previewId
        ? "Live · You and Rocko share this app. Focus the preview to use page hotkeys."
        : "Preview closed. Open the saved app to try it here.");
      current.panel.dataset.state = current.error ? "error" : current.previewId ? "live" : "closed";
      drawControls(); schedule();
    }
  }

  async function observe({deadline=Infinity}={}) {
    const budget=()=>({timeoutMs:Math.max(1,Math.min(45000,deadline-Date.now()))});
    const result = await call("preview.view", {}, true,budget());
    if (!result) return;
    current.snapshot = result.snapshot;
    const frame = await call("preview.frame", {}, true,budget());
    showFrame(frame);
  }

  async function reconnectOpening(selected,deadline) {
    stopProgress();
    while(selected===current&&!suspended&&Date.now()<deadline) {
      const remaining=deadline-Date.now();
      current.notice.textContent='Still starting. Checking the existing preview; the open request will not be repeated.';
      let saved;
      try {saved=await call('preview.lookup',{},true,{timeoutMs:Math.max(1,Math.min(5000,remaining))});}
      catch(error) {if(error?.code!=='ui.request_timeout'&&error?.status!==408)throw error;}
      if(selected!==current||suspended)return;
      if(saved?.state==='ready'&&typeof saved.preview_id==='string') {
        current.previewId=saved.preview_id;await observe({deadline});return;
      }
      if(saved?.state==='closed')break;
      if(Date.now()<deadline)await new Promise(resolve=>setTimeout(resolve,Math.min(2000,deadline-Date.now())));
    }
    if(selected===current&&!suspended)throw Object.assign(new Error('Preview startup could not be confirmed within two minutes.'),
      {code:'ui.preview_start_unconfirmed',userMessage:'The preview is not confirmed yet. Try Open app preview to check again. This checks for an existing preview before starting one.'});
  }

  async function interact(ref, interaction, argument = "") {
    const selected = current;
    const result = await call("preview.interact", { ref, interaction,
      ...(interaction === "fill" ? { text: argument } : {}),
      ...(interaction === "select_option" ? { option: argument } : {}),
      ...(interaction === "press" ? { key: argument } : {}) });
    if (result && current === selected) {
      current.snapshot = result.interaction?.observation || null;
      showFrame(await call("preview.frame", {}, true));
    }
  }

  function drawControls() {
    const { controls } = current;
    controls.replaceChildren();
    const open = el("button", current.previewId ? "Refresh controls" : "Open app preview", "button primary");
    open.disabled = current.busy;
    open.addEventListener("click", () => work(async () => {
      if (!current.previewId) {
        const existing=await call('preview.lookup',{},true);
        if(!existing)return;
        if(existing.state==='starting') {await reconnectOpening(current,current.openingDeadline);return;}
        const opened = existing.state==='ready'?existing:await call("preview.open");
        if (!opened) return;
        if (opened.state !== "ready") {await reconnectOpening(current,current.openingDeadline);return;}
        current.previewId = opened.preview_id;
      }
      await observe({deadline:current.openingDeadline});
    },{opening:!current.previewId}));
    controls.append(open);
    if(current.rawError) {
      const details=technicalErrorDetails(current.rawError,{element:(tag,css,text)=>el(tag,text,css)});
      if(details)controls.append(details);
    }
    if (!current.previewId) return;
    const close = el("button", "Close app preview", "button secondary");
    close.disabled = current.busy;
    close.addEventListener("click", () => work(async () => {
      const result = await call("preview.close");
      if (result?.closed === true && result.clean === true) {
        current.previewId = null; current.snapshot = null;
        current.image.hidden = true; current.image.removeAttribute("src");
        current.lookups = 90;
      }
    }));
    controls.append(close);
    const details = el("details");
    const selected = current;
    details.open = current.controlsOpen;
    details.addEventListener("toggle", () => {
      if (current === selected && details.isConnected) current.controlsOpen = details.open;
    });
    details.append(el("summary", "Buttons, fields and hotkeys"));
    for (const node of current.snapshot?.nodes || []) {
      if (node.kind !== "interactive" && node.role !== "main") continue;
      const row = el("div", null, "canvas-browser-node-row");
      const controlName=node.role === "main" ? "Page keyboard shortcuts" : node.name || node.role || "Page control";
      row.append(el("strong", controlName));
      const action = el("select");
      action.setAttribute("aria-label", `Action for ${controlName}`);action.title=`Control reference: ${node.ref}`;
      action.disabled=current.busy || node.disabled===true;
      for (const name of previewControlActions(node)) {
        const label=({click:'Click',fill:'Enter text',select_option:'Choose option',press:'Keyboard shortcut',check:'Check',uncheck:'Uncheck'})[name];
        const option = el("option", label); option.value = name; action.append(option);
      }
      action.value=previewControlActions(node)[0];
      const argument = el("input"); argument.maxLength = 4096;
      argument.disabled=current.busy || node.disabled===true;
      argument.setAttribute("aria-label", `Value for ${controlName}`);
      const run = el("button", "Run", "button secondary"); run.disabled = current.busy || node.disabled === true;
      function describeAction() {
        argument.hidden=!['fill','select_option','press'].includes(action.value);
        argument.placeholder=action.value==='press'?'Key, e.g. Space, Enter or ArrowRight':action.value==='select_option'?'Option value':'Text to enter';
        run.textContent=({click:'Click',fill:'Enter text',select_option:'Choose',press:'Press key',check:'Check',uncheck:'Uncheck'})[action.value]||'Run';
      }
      action.addEventListener('change',describeAction);describeAction();
      run.addEventListener("click", () => work(() => interact(node.ref, action.value, argument.value)));
      row.append(action, argument, run); details.append(row);
    }
    controls.append(details);
  }

  return {
    render(node, canvasId) {
      if (!current || current.canvasId !== canvasId || current.artifactId !== node.reference_id) {
        stopWatching();
        current = { canvasId, artifactId: node.reference_id, previewId: null, snapshot: null, lookups: 0,
          busy: false, error: null, panel: null, image: null, notice: null, controls: null, controlsOpen: false };
      }
      const panel = el("section", null, "canvas-managed-preview");
      panel.dataset.state = current.error ? "error" : current.previewId ? "live" : "connecting";
      const notice = el("p", current.error || (current.previewId
        ? "Live · You and Rocko share this app. Focus the preview to use page hotkeys."
        : "Waiting for Rocko’s live preview. You can also open the saved app below."), "canvas-preview-status");
      notice.setAttribute("role", "status");
      const image = current.image || el("img", null, "canvas-artifact-image");
      if (!current.image) image.addEventListener("keydown", event => {
        if (!current || suspended || current.busy || event.ctrlKey || event.metaKey || event.altKey) return;
        const key = event.key === " " ? "Space" : event.key;
        if (!/^[a-zA-Z0-9]$/.test(key) && !["Space", "Enter", "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", "Home", "End", "PageUp", "PageDown"].includes(key)) return;
        const page = current.snapshot?.nodes.find(node => node.role === "main");
        if (!page) return;
        event.preventDefault(); event.stopPropagation();
        return work(() => interact(page.ref, "press", key));
      });
      image.hidden = !image.src;
      image.tabIndex = 0;
      image.alt = node.label || "Live app preview";
      image.setAttribute("aria-label", `${image.alt}; focus for page keyboard shortcuts`);
      const controls = el("div", null, "canvas-editor-actions");
      Object.assign(current, { panel, notice, image, controls });
      panel.append(notice, image, controls); drawControls(); schedule();
      return panel;
    },
    suspend() { suspended = true; stopWatching(); },
    resume() { suspended = false; schedule(); },
    dispose() { suspended = true; stopWatching(); current = null; }
  };
}
