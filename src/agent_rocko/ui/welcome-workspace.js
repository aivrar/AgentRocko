import { CLI_ACCOUNT_NAMES, waitingForPrimary } from "./setup-options.js";
"use strict";

import { createFirstConnectionRenderer } from "./first-connection.js";
import { readSetupHardware } from "./setup-hardware.js";
import { ROCKO_PICTURE } from "./rocko-brand.js";

const PATHS = [
  ["cli", "Use an AI account", "Codex, Grok or Claude", "Sign in to Codex, Grok or Claude through Agent Rocko. No local GPU needed."],
  ["api", "Connect an API", "Hosted or your own server", "Choose a provider, add a key and check a reply. Free tiers depend on your account."],
  ["lmstudio", "Use LM Studio", "Models you already run", "Connect its server and choose a model. Keep using LM Studio's loading controls."],
  ["local", "Run on this computer", "Optional local engines", "Use one GPU or a selected group. Supported engines can split a model across your cards. Review setup before starting."],
];
const GIB = 1073741824;
export function createWelcomeWorkspaceRenderer({ panel, applicationClient, makeIdentity, navigate,
  prepareChat, getPreferences = () => ({ ready: false, saving: false }), hideWelcome = () => {},
  documentRef = globalThis.document }) {
  return function renderWelcomeWorkspace() {
    const el = (tag, className = "", text = "") => {
      const node = documentRef.createElement(tag); node.className = className; node.textContent = text; return node;
    };
    const root = el("section", "welcome-stack welcome-setup");
    const hero = el("section", "welcome-hero welcome-intro");
    const copy = el("div", "welcome-copy");
    const title = el("h2", "", "Meet Rocko. Let's get connected.");
    const introKicker = el("span", "panel-kicker", "YOUR FIRST CONNECTION");
    const introText = el("p", "", "Start with one AI connection. Then talk to Rocko to set up more models, build, create and get things done.");
    copy.append(introKicker, title,
      introText);
    const steps = el("ol", "welcome-progress");
    const stepItems = [];
    const stepActions = [() => { hardware.scrollIntoView?.({ block: "start" }); refresh.focus?.(); },
      () => { (form.hidden ? chooser : form).scrollIntoView?.({ block: "start" }); (form.hidden ? pathButtons[0] : back)?.focus?.(); },
      () => navigate("chat", "conversation")];
    for (const [index, text] of ["Check your computer", "Connect one AI", "Talk to Rocko"].entries()) {
      const item = el("li"), action = button(text, stepActions[index]);
      const progress = el("small", "", index === 0 ? "Checking…" : index === 1 ? "Choose a connection" : "Connect an AI first");
      if (index === 2) action.disabled = true;
      item.append(action, progress); steps.append(item); stepItems.push({ action, progress });
    }
    copy.append(steps);
    const startActions = el("div", "quick-actions");
    let installAccount = null;
    const start = button("Choose a connection", () => installAccount ? openPath("cli", "Use an AI account") : stepActions[1](), true);
    startActions.append(start);
    copy.append(startActions);
    const picture = el("img", "welcome-rocko"); picture.src = ROCKO_PICTURE;
    picture.alt = "Rocko, your cyborg dog assistant"; picture.width = 256; picture.height = 256;
    hero.append(copy, picture);
    const status = el("section", "panel welcome-connection-status");
    status.setAttribute("aria-live", "polite");
    const statusText = el("p", "", "Checking your saved connection...");
    const chat = button("Open Chat", () => navigate("chat", "conversation"), true); chat.hidden = true;
    const guide = button("Let Rocko guide my setup", () => {
      if (prepareChat?.('Check my available connections and system resources. Help me choose and set up any useful additional AI accounts, local models, workers and an independent reviewer. Ask me about missing information and explain each proposed download or install first.')) navigate("chat", "conversation");
      else statusText.textContent = "Open Chat once Rocko's conversation is available, then ask for help setting up your models and accounts.";
    }); guide.hidden = true;
    const statusActions = el("div", "quick-actions"); statusActions.append(chat, guide);
    status.append(statusText, statusActions);
    const hardware = el("section", "panel welcome-hardware");
    const hardwareHeading = el("div", "welcome-section-heading");
    const hardwareText = el("div", "welcome-hardware-facts");
    const resourceNote = el("p", "creator-help", "Checking only local resource information. No model, download or sign-in starts.");
    const refresh = button("Check again", () => { if (active && !busy) { savedStatus(); inspect(); } });
    hardwareHeading.append(el("h3", "", "Your computer, your options"), refresh);
    hardware.append(hardwareHeading, hardwareText, resourceNote);
    const chooser = el("section", "welcome-chooser");
    const chooserHeading = el("h3", "", "How would you like to connect?");
    const choices = el("div", "welcome-paths");
    const localHint = el("p", "welcome-path-hint", "Choose GPUs and review their memory limits before loading a local model.");
    const pathButtons = [];
    const form = el("section", "welcome-connection-form"); form.hidden = true;
    const formHeading = el("div", "welcome-section-heading");
    const formTitle = el("h3");
    const back = button("Choose another way", () => closeForm());
    const formPanel = el("div");
    formHeading.append(formTitle, back); form.append(formHeading, formPanel);
    for (const [path, label, subtitle, description] of PATHS) {
      const card = el("article", "panel welcome-path");
      card.append(el("span", "panel-kicker", subtitle), el("h4", "", label), el("p", "", description));
      if (path === "local") card.append(localHint);
      const choose = button(label, () => openPath(path, label)); choose.dataset.setupPath = path;
      pathButtons.push(choose); card.append(choose); choices.append(card);
    }
    chooser.append(chooserHeading, el("p", "creator-help", "No dedicated GPU? An account or hosted API works too. You can add other connections later."), choices);
    const footer = el("div", "welcome-footer");
    const dismiss = button("Hide Welcome", hideWelcome);
    footer.append(el("p", "creator-help", "Only need one connection to begin. Optional engines and creative tools can wait until Rocko is ready to help."), dismiss);
    const shortcuts = el("section", "panel welcome-shortcuts");
    shortcuts.append(el("h3", "", "Find your way around"), el("p", "creator-help", "Open a workspace to explore. These shortcuts never start a download, load a model or send a message."));
    const links = el("div", "welcome-shortcut-grid");
    for (const [label, description, workspace, tab] of [
      ["Chat with Rocko", "Ask for help once your AI is connected", "chat", "conversation"],
      ["AI connections", "Accounts, APIs and local servers", "models", "connect"],
      ["Find local models", "Search models before downloading", "models", "library"],
      ["Load a model", "Choose an engine, GPUs and context", "models", "load"],
      ["Active work", "Follow tasks and background jobs", "work", "active"],
      ["Media library", "Find, play and organize your creations", "media", "library"],
      ["Video projects", "Assemble and edit a project", "projects", "video"],
    ]) {
      const link = button(label, () => navigate(workspace, tab));
      link.append(el("small", "", description)); links.append(link);
    }
    shortcuts.append(links);
    root.append(hero, status, chooser, form, hardware, shortcuts, footer); panel().replaceChildren(root);
    let active = true, disposed = false, busy = false, child = null, epoch = 0;
    let primaryPoll;
    const controllers = new Set();
    function button(text, action, primaryStyle = false) {
      const node = el("button", `button ${primaryStyle ? "primary" : "secondary"}`, text);
      node.type = "button"; node.addEventListener("click", action); return node;
    }
    function preferences() { const value = getPreferences(); dismiss.disabled = !value.ready || value.saving; }
    function showPrimary(value) {
      if (!value || value.schema_version !== 1 || typeof value.available !== "boolean") throw new Error("Invalid connection status");
      const p = value.harness?.primary;
      clearTimeout(primaryPoll);
      if (!child && p?.apply_mode === "when_idle") primaryPoll = setTimeout(savedStatus, 1000);
      const configured = p?.configured_cli_transport || p?.configured_route_ref || p?.configured_local_route_ref;
      const loaded = configured && (p?.loaded_transport || p?.loaded_route_ref);
      const restart = value.restart_required || value.harness?.restart_required;
      const ready = value.primary_chat_ready ?? Boolean(value.available && loaded && !restart && !value.load_error && !value.harness?.error);
      introKicker.textContent = ready ? "YOUR WORKSPACE" : "YOUR FIRST CONNECTION";
      chat.hidden = guide.hidden = !ready;
      installAccount = p?.installation_message && CLI_ACCOUNT_NAMES[p.loaded_transport];
      start.textContent = installAccount ? `Install ${installAccount} software` : "Choose a connection";
      start.hidden = ready || (Boolean(installAccount) && Boolean(child));
      stepItems[1].progress.textContent = ready ? "AI selected" : restart ? "Restart needed" : configured ? "Finish setup" : "Choose a connection";
      stepItems[2].action.disabled = !ready;
      stepItems[2].progress.textContent = ready ? "Ready to try a message" : "Connect an AI first";
      title.textContent = ready ? "Welcome back. Let's talk to Rocko." : "Meet Rocko. Let's get connected.";
      introText.textContent = ready ? "Your AI connection is selected. Open Chat to get started, or explore more connection options below." : "Start with one AI connection. Then talk to Rocko to set up more models, build, create and get things done.";
      if (!value.available) statusText.textContent = "Saved connection status is unavailable. You can check again or open the connection form.";
      else if (p?.installation_message) statusText.textContent = p.installation_message;
      else if (!ready && (value.load_error || value.harness?.error)) statusText.textContent = "Your saved setup needs attention. Open its connection form to check the configuration.";
      else if (p?.apply_mode === "when_idle") statusText.textContent = waitingForPrimary;
      else if (p?.apply_reason) statusText.textContent = p.apply_reason;
      else if (restart && !ready) statusText.textContent = "Connection saved. Shut down and reopen Agent Rocko to apply it, then return here and open Chat.";
      else if (p?.needs_local_load) statusText.textContent = "Local model selected. Load the saved setup in Models > Load, then open Chat.";
      else if (ready) statusText.textContent = "Your primary AI is selected. Try a message in Chat, or ask Rocko to guide the rest of your setup. Account access is checked when you send a message. If sign-in fails, open Models > Connect AI to reconnect.";
      else if (configured) statusText.textContent = "A primary AI is saved. Finish its setup to use it. Local models must also be loaded before chat can work.";
      else statusText.textContent = "Let's give Rocko its first AI connection. Choose any option below; you don't need a local model to get started.";
    }
    async function invoke(path, options) {
      const controller = new AbortController(); controllers.add(controller);
      try { return await applicationClient.invoke(path, { ...options, signal: controller.signal, timeoutMs: 15000 }); }
      finally { controllers.delete(controller); }
    }
    async function savedStatus() {
      const current = epoch;
      try {
        const value = await invoke("/models/fleet", { method: "POST", body: { action: "endpoints.status" }, readOnly: true });
        if (active && current === epoch) showPrimary(value);
      } catch { if (active && current === epoch) {
        chat.hidden = guide.hidden = true; start.hidden = false;
        stepItems[1].progress.textContent = "Could not check";
        stepItems[2].action.disabled = true; stepItems[2].progress.textContent = "Check connection first";
        statusText.textContent = "Saved connection status could not be checked. Choose a connection below or check again.";
      } }
    }
    async function inspect() {
      if (!active || busy) return;
      const current = epoch;
      busy = true; refresh.disabled = true; hardware.setAttribute("aria-busy", "true");
      stepItems[0].progress.textContent = "Checking…";
      hardwareText.replaceChildren(el("p", "welcome-checking", "Checking CPU, memory and visible GPUs..."));
      try {
        const result = await invoke("/resources?action=hardware", { method: "GET", readOnly: true });
        const { host, gpu } = readSetupHardware(result);
        if (!active || current !== epoch) return;
        stepItems[0].progress.textContent = host.state === "available" || gpu.state === "available" ? "Checked" : "Not reported";
        hardwareText.replaceChildren();
        const fact = (label, text) => { const line = el("div", "welcome-hardware-fact"); line.append(el("strong", "", label), el("span", "", text)); hardwareText.append(line); };
        const gib = bytes => (bytes / GIB).toFixed(1);
        if (host.state === "available") {
          fact("CPU", `${host.logical_cpu_count} logical processors available to Agent Rocko`);
          fact("Memory", `${gib(host.ram_available_bytes)} GiB available / ${gib(host.ram_total_bytes)} GiB in Agent Rocko's environment`);
        } else fact("CPU & memory", "Not reported. Account and API connections are still options.");
        if (gpu.state === "available" && gpu.devices.length) {
          for (const d of gpu.devices) fact(d.name, `${gib(d.vram_free_bytes)} GiB VRAM free / ${gib(d.vram_total_bytes)} GiB`);
          const count = gpu.devices.length;
          localHint.textContent = `${count} visible NVIDIA GPU${count === 1 ? "" : "s"}. Choose your GPU group in Models > Load. Splitting depends on the engine; memory budgets remain per card.`;
        } else {
          fact("GPU", gpu.state === "available" ? "No NVIDIA device visible to Agent Rocko. Other GPU types were not checked." : "GPU information is unavailable; this does not mean you have no GPU.");
          localHint.textContent = "CPU inference may be possible. Check memory and supported hardware in Models before downloading.";
        }
        const h = result.headroom;
        if (h?.state === "available" && h.advisory_only === true && Number.isSafeInteger(h.ram_headroom_bytes) && h.ram_headroom_bytes >= 0) {
          fact("System headroom", `${gib(h.ram_headroom_bytes)} GiB RAM after system reserves`);
          if (h.suggested_action === "defer_new_batch") localHint.textContent = "Your system is busy. Use an account/API now, or wait for pressure to ease before loading local models.";
        }
        resourceNote.textContent = "A current snapshot, not a model-size or speed guarantee. GPU details cover visible NVIDIA devices; Agent Rocko rechecks resources before admitting a load. Nothing was installed or loaded.";
      } catch {
        if (active && current === epoch) {
          stepItems[0].progress.textContent = "Could not check";
          hardwareText.replaceChildren(el("p", "", "Hardware could not be checked. You can still connect an account, hosted API or running local server."));
          localHint.textContent = "Hardware information is unknown. Review resources in Models before choosing a local load.";
          resourceNote.textContent = "Check again to retry. No CPU, GPU or memory capacity has been assumed.";
        }
      } finally { if (active && current === epoch) { busy = false; refresh.disabled = false; hardware.setAttribute("aria-busy", "false"); } }
    }
    function closeForm() {
      child?.dispose(); child = null; savedStatus(); formPanel.replaceChildren(); form.hidden = true; chooser.hidden = false;
      pathButtons[0]?.focus?.();
    }
    function openPath(path, label) {
      if (!active) return;
      child?.dispose(); chooser.hidden = true; form.hidden = false; formTitle.textContent = label;
      child = createFirstConnectionRenderer({ panel: () => formPanel, applicationClient, makeIdentity,
        documentRef, navigate, prepareChat, initialPath: path, onStatus: value => { if (active) showPrimary(value); } })();
      back.focus?.();
    }
    preferences(); savedStatus(); inspect();
    return {
      onProductState() { preferences(); },
      suspend() { clearTimeout(primaryPoll); active = false; epoch += 1; busy = false; refresh.disabled = false; hardware.setAttribute("aria-busy", "false"); child?.suspend(); for (const c of controllers) c.abort(); },
      resume() { if (!disposed) { active = true; preferences(); child?.resume(); if (!child) { savedStatus(); inspect(); } } },
      dispose() { clearTimeout(primaryPoll); disposed = true; active = false; epoch += 1; child?.dispose(); for (const c of controllers) c.abort(); },
    };
  };
}
