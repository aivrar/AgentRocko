"use strict";

function node(tag, text = null, className = "") {
  const value = document.createElement(tag);
  if (text !== null) value.textContent = text;
  value.className = className;
  return value;
}

/** Managed size cache controls; never downloads weights or starts a worker. */
export function createWhisperPanel({ client, makeIdentity }) {
  const root = node("section", null, "creator-result-panel");
  let observed = null, workerId = "", size = "base", action = "whisper_load", plan = null;
  let busy = false, disposed = false, controller = null, operation = null;
  let feedback = "Load a Whisper worker in Models & engine, then refresh sizes to see which transcription models are installed and loaded. Add other sizes from Models > Install.";

  function button(label, task, disabled = busy) {
    const value = node("button", label, "button secondary");
    value.type = "button"; value.disabled = disabled;
    value.addEventListener("click", task);
    return value;
  }
  async function run(task) {
    if (busy || disposed) return;
    busy = true; controller = new AbortController(); draw();
    try { await task(controller.signal); }
    catch (error) { feedback = error?.message || String(error); }
    finally { busy = false; controller = null; if (!disposed) draw(); }
  }
  async function refresh(signal) {
    const value = await client.readWhisperStatus({ signal });
    if (disposed) return;
    observed = value.upstream;
    if (!observed.workers.some(worker => worker.worker_id === workerId)) workerId = observed.workers[0]?.worker_id || "";
    plan = null;
  }
  function select(label, options, current, change) {
    const field = node("label", null, "creator-field");
    field.append(node("span", label));
    const control = node("select", null, "creator-input"); control.setAttribute("aria-label", label); control.disabled = busy;
    for (const [key, text] of options) control.append(new Option(text, key));
    control.value = current; control.addEventListener("change", () => { change(control.value); plan = null; draw(); });
    field.append(control); return field;
  }
  function draw() {
    if (disposed) return;
    root.replaceChildren(node("h4", "Whisper sizes"));
    const status = node("p", feedback, "creator-field-help"); status.setAttribute("role", "status"); status.setAttribute("aria-live", "polite");
    root.append(status, button("Refresh sizes", () => run(async signal => {
      await refresh(signal); feedback = observed?.workers.length ? "Size observations refreshed. Unknown means the worker did not answer." : "No Whisper workers. Load one above first.";
    })));
    if (!observed) return;
    const worker = observed.workers.find(row => row.worker_id === workerId);
    const fields = node("div", null, "creator-form-grid");
    fields.append(select("Whisper worker", observed.workers.map((row, index) => [row.worker_id, `${index + 1}: ${row.device} / ${row.status} / ${row.worker_id.slice(-8)}`]), workerId, value => { workerId = value; }),
      select("Whisper size", Object.entries(observed.available_models).map(([key, info]) => [key, `${key} (${info.vram}) - ${observed.installed_sizes.includes(key) ? "installed" : "not installed"}`]), size, value => { size = value; }),
      select("Size action", [["whisper_load", "Load size"], ["whisper_unload", "Unload size"]], action, value => { action = value; }));
    root.append(fields, node("p", worker?.observation === "observed" ? `Loaded: ${worker.loaded_sizes.join(", ") || "none"}. Up to two sizes are cached per worker.` : "Loaded sizes: unknown or unavailable.", "creator-field-help"),
      node("p", "Size changes use this worker only and never download weights. Approximate GPU memory is shown per size; cached sizes share the worker's memory.", "creator-field-help"));
    const controls = node("div", null, "creator-actions");
    const allowed = worker?.status === "ready" && worker?.observation === "observed" && (action === "whisper_unload" || observed.installed_sizes.includes(size));
    controls.append(button("Review size", () => run(async signal => {
      const value = await client.whisperLifecycle({ action, workerId, size, signal });
      plan = value.plan; feedback = plan.allowed ? `Reviewed ${size} on ${plan.device}. No download or worker startup.` : "Worker or installed content changed. Refresh sizes.";
    }), busy || !allowed), button("Apply size", () => run(async signal => {
      const reviewed = plan; plan = null; operation = makeIdentity("tts-whisper");
      feedback = `Applying ${reviewed.size}...`; draw();
      try {
        await client.whisperLifecycle({ action: reviewed.action, workerId: reviewed.worker_id, size: reviewed.size,
          operationId: operation, idempotencyKey: makeIdentity("tts-whisper-key"),
          confirmation: `${reviewed.action}:${reviewed.worker_id}:${reviewed.size}`, signal });
      } catch (error) {
        observed = null;
        throw new Error(`${error?.message || error}. Action not confirmed; inspect operation ${operation} and refresh before recovery.`);
      }
      await refresh(signal); feedback = `${reviewed.size} ${reviewed.action === "whisper_load" ? "loaded" : "unloaded"}.`;
    }), busy || !plan?.allowed));
    root.append(controls);
    if (operation) { const line = node("code", `Operation: ${operation}`); line.style.overflowWrap = "anywhere"; root.append(line); }
  }
  draw();
  return { element: root, cancel: () => controller?.abort(), dispose: () => { disposed = true; controller?.abort(); } };
}
