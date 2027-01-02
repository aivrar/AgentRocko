// The split owns presentation only; Canvas keeps its existing scoped authority.
// Supports 4 layouts: balanced (50/50, legacy default), canvas_focus (70/30 Canvas-first),
// stacked (top/bottom split for narrow windows), and full (full-pane Canvas with quick Chat toggle).

export const CHAT_CANVAS_LAYOUTS = Object.freeze(["canvas_focus", "balanced", "stacked", "full"]);

export function chatCanvasGeometry(available, preferred = 440, mode = "balanced") {
  const width = Math.max(0, Number(available) || 0);
  const layoutMode = CHAT_CANVAS_LAYOUTS.includes(mode) ? mode : "balanced";

  if (layoutMode === "full") {
    return {
      mode: "full",
      split: false,
      stacked: false,
      full: true,
      minimum: 340,
      maximum: Math.max(340, width),
      width: Math.round(Math.max(340, width))
    };
  }

  if (layoutMode === "stacked") {
    return {
      mode: "stacked",
      split: false,
      stacked: true,
      full: false,
      minimum: 220,
      maximum: Math.max(340, width),
      width: Math.round(Math.max(340, width))
    };
  }

  if (layoutMode === "canvas_focus") {
    // Canvas-first 70/30 split: Chat slims down to a 280px rail, Canvas expands up to 78% with no 800px cap.
    const minChat = 280;
    const minCanvas = 320;
    const splitter = 10;
    const canSplit = width >= minChat + minCanvas + splitter;
    const maximum = Math.max(minCanvas, width - minChat - splitter);
    const defaultWidth = Math.round(Math.max(minCanvas, Math.min(maximum, width * 0.68)));
    const numeric = preferred === null || preferred === "" ? NaN : Number(preferred);
    const requested = Number.isFinite(numeric) ? numeric : defaultWidth;
    return {
      mode: "canvas_focus",
      split: canSplit,
      stacked: false,
      full: false,
      minChat,
      minimum: minCanvas,
      maximum,
      width: Math.round(Math.min(maximum, Math.max(minCanvas, requested)))
    };
  }

  // Legacy balanced mode (preserves exact existing contract for chat-canvas.test.mjs)
  const maximum = Math.max(340, Math.min(800, width - 490));
  const numeric = preferred === null || preferred === "" ? NaN : Number(preferred);
  const requested = Number.isFinite(numeric) ? numeric : 440;
  return {
    mode: "balanced",
    split: width >= 850,
    stacked: false,
    full: false,
    minChat: 480,
    minimum: 340,
    maximum,
    width: Math.round(Math.min(maximum, Math.max(340, requested)))
  };
}

export function clampStackedPercent(value, fallback = 56) {
  const num = Number(value);
  if (!Number.isFinite(num)) return fallback;
  return Math.round(Math.min(75, Math.max(32, num)));
}

export function mountChatCanvas({
  stage,
  conversation,
  loadCanvas,
  openWorkspace,
  storage = null,
  initialLayout = "canvas_focus",
  onLayoutChange = null
}) {
  const make = (tag, className, text = "") => {
    const node = document.createElement(tag);
    node.className = className;
    node.textContent = text;
    return node;
  };
  const toggle = make("button", "button secondary", "Side canvas");
  toggle.type = "button";
  toggle.setAttribute("aria-expanded", "false");
  toggle.setAttribute("aria-controls", "chat-canvas-pane");
  toggle.dataset.focusKey = "conversation.canvas";
  const pane = make("aside", "chat-canvas-pane");
  pane.id = "chat-canvas-pane";
  pane.setAttribute("aria-label", "Chat Canvas");
  pane.hidden = true;
  const head = make("header", "chat-canvas-header");
  const title = make("h2", "", "Canvas");

  // Layout switcher right inside Canvas header: 70/30, 50/50, Stack (top/bottom), Full pane
  const layoutGroup = make("div", "chat-canvas-layout-group");
  layoutGroup.setAttribute("role", "group");
  layoutGroup.setAttribute("aria-label", "Canvas layout");
  const layoutButtons = new Map();
  for (const [modeId, shortLabel, tip] of [
    ["canvas_focus", "70/30", "Canvas-first split (big Canvas/Browser + slim Chat rail)"],
    ["balanced", "50/50", "Balanced side-by-side split"],
    ["stacked", "Stack", "Top/bottom split for narrow windows"],
    ["full", "Full", "Full-pane Canvas with quick Chat toggle"]
  ]) {
    const btn = make("button", "button secondary chat-canvas-layout-btn", shortLabel);
    btn.type = "button";
    btn.title = tip;
    btn.dataset.canvasLayout = modeId;
    btn.setAttribute("aria-pressed", "false");
    layoutGroup.append(btn);
    layoutButtons.set(modeId, btn);
  }

  // Focused/full mode shows one side at a time; "Show chat" hides the pane without disposing it.
  const showChat = make("button", "button secondary", "Show chat");
  showChat.type = "button";
  showChat.hidden = true;
  const expand = make("button", "button secondary", "Open full workspace");
  expand.type = "button";
  expand.addEventListener("click", openWorkspace);
  const close = make("button", "button secondary", "Close");
  close.type = "button";
  close.setAttribute("aria-label", "Close chat Canvas");
  head.append(title, layoutGroup, showChat, expand, close);
  const host = make("div", "chat-canvas-content");
  pane.append(head, host);
  const separator = make("div", "chat-canvas-resizer");
  separator.setAttribute("role", "separator");
  separator.setAttribute("aria-label", "Resize chat Canvas");
  separator.setAttribute("aria-orientation", "vertical");
  separator.setAttribute("aria-controls", pane.id);
  separator.tabIndex = 0;
  separator.hidden = true;
  stage.classList.add("chat-canvas-stage");
  stage.append(conversation, separator, pane);

  let preferred = null;
  try {
    const rawW = storage?.getItem("ar.chatCanvas.width");
    if (rawW) preferred = Number(rawW);
  } catch (_) {}
  let stackedPercent = 56;
  try {
    const rawH = storage?.getItem("ar.chatCanvas.stackedPercent");
    if (rawH) stackedPercent = clampStackedPercent(rawH, 56);
  } catch (_) {}
  let layoutMode = CHAT_CANVAS_LAYOUTS.includes(initialLayout) ? initialLayout : "canvas_focus";
  try {
    const savedMode = storage?.getItem("ar.chatCanvas.layout");
    if (savedMode && CHAT_CANVAS_LAYOUTS.includes(savedMode)) layoutMode = savedMode;
  } catch (_) {}

  let opened = false;
  let focusView = "canvas";
  let disposed = false;
  let suspended = false;
  let mount = null;
  let epoch = 0;
  let drag = null;
  let geometry = chatCanvasGeometry(stage.clientWidth, preferred, layoutMode);

  const layout = () => {
    geometry = chatCanvasGeometry(stage.clientWidth, preferred, layoutMode);
    const stacked = opened && geometry.stacked;
    const focused = opened && !geometry.split && !stacked;
    const chatView = focused && focusView === "chat";
    stage.classList.toggle("canvas-open", opened);
    stage.classList.toggle("canvas-split", opened && geometry.split);
    stage.classList.toggle("canvas-split-wide", opened && geometry.split && geometry.mode === "canvas_focus");
    stage.classList.toggle("canvas-stacked", stacked);
    stage.classList.toggle("canvas-focused", focused && !chatView);
    stage.dataset.canvasLayout = geometry.mode;
    pane.hidden = !opened || chatView;
    showChat.hidden = !focused;
    toggle.textContent = chatView ? "Back to Canvas" : "Side canvas";
    toggle.setAttribute("aria-expanded", String(opened && !chatView));
    stage.style.setProperty("--chat-canvas-width", `${geometry.width}px`);
    stage.style.setProperty("--chat-min-width", `${geometry.minChat ?? 480}px`);
    stage.style.setProperty("--chat-canvas-stacked-height", `${stackedPercent}%`);
    separator.hidden = !opened || (!geometry.split && !stacked);
    separator.setAttribute("aria-orientation", stacked ? "horizontal" : "vertical");
    if (stacked) {
      separator.setAttribute("aria-valuemin", "32");
      separator.setAttribute("aria-valuemax", "75");
      separator.setAttribute("aria-valuenow", String(stackedPercent));
      separator.setAttribute("aria-valuetext", `${stackedPercent} percent height`);
    } else {
      separator.setAttribute("aria-valuemin", String(geometry.minimum));
      separator.setAttribute("aria-valuemax", String(geometry.maximum));
      separator.setAttribute("aria-valuenow", String(geometry.width));
      separator.setAttribute("aria-valuetext", `${geometry.width} pixels`);
    }
    for (const [modeId, btn] of layoutButtons) {
      btn.setAttribute("aria-pressed", String(modeId === layoutMode));
    }
    conversation.inert = focused && !chatView;
  };

  const setLayoutMode = (nextMode, { persist = true, notify = true } = {}) => {
    if (!CHAT_CANVAS_LAYOUTS.includes(nextMode)) return;
    layoutMode = nextMode;
    focusView = "canvas";
    if (nextMode === "canvas_focus") preferred = null; // Reset to clean 70/30 proportion
    else if (nextMode === "balanced") preferred = 440;
    if (persist) {
      try { storage?.setItem("ar.chatCanvas.layout", layoutMode); } catch (_) {}
    }
    layout();
    if (notify && typeof onLayoutChange === "function") onLayoutChange(layoutMode);
  };

  for (const [modeId, btn] of layoutButtons) {
    btn.addEventListener("click", () => setLayoutMode(modeId));
  }

  const setFocusView = (view) => {
    focusView = view;
    layout();
    (view === "chat" ? toggle : showChat).focus();
  };
  const saveSize = () => {
    try {
      if (layoutMode === "stacked") storage?.setItem("ar.chatCanvas.stackedPercent", String(stackedPercent));
      else if (preferred !== null) storage?.setItem("ar.chatCanvas.width", String(preferred));
    } catch (_) {}
  };
  const endDrag = () => {
    if (drag !== null) saveSize();
    drag = null;
    stage.classList.remove("canvas-resizing");
  };
  separator.addEventListener("pointerdown", (event) => {
    if (event.button !== 0) return;
    event.preventDefault();
    separator.focus();
    drag = layoutMode === "stacked"
      ? { axis: "y", y: event.clientY, percent: stackedPercent, height: Math.max(240, stage.clientHeight) }
      : { axis: "x", x: event.clientX, width: geometry.width };
    separator.setPointerCapture(event.pointerId);
    stage.classList.add("canvas-resizing");
  });
  separator.addEventListener("pointermove", (event) => {
    if (drag === null) return;
    if (drag.axis === "y") {
      const deltaPct = ((event.clientY - drag.y) / drag.height) * 100;
      stackedPercent = clampStackedPercent(drag.percent + deltaPct, 56);
    } else {
      preferred = chatCanvasGeometry(stage.clientWidth, drag.width + drag.x - event.clientX, layoutMode).width;
    }
    layout();
  });
  separator.addEventListener("pointerup", endDrag);
  separator.addEventListener("lostpointercapture", endDrag);
  separator.addEventListener("pointercancel", endDrag);
  separator.addEventListener("keydown", (event) => {
    if (layoutMode === "stacked") {
      if (!["ArrowUp", "ArrowDown", "Home", "End"].includes(event.key)) return;
      event.preventDefault();
      stackedPercent = event.key === "Home" ? 32 : event.key === "End" ? 75
        : clampStackedPercent(stackedPercent + (event.key === "ArrowDown" ? 4 : -4), 56);
      layout();
      saveSize();
      return;
    }
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
    event.preventDefault();
    preferred = event.key === "Home" ? geometry.minimum : event.key === "End" ? geometry.maximum
      : geometry.width + (event.key === "ArrowLeft" ? 1 : -1) * (event.shiftKey ? 50 : 20);
    preferred = chatCanvasGeometry(stage.clientWidth, preferred, layoutMode).width;
    layout();
    saveSize();
  });
  const saveOpen = (isOpen) => {
    try { storage?.setItem?.("ar.chatCanvas.open", isOpen ? "1" : "0"); } catch (_) {}
  };
  const hide = () => {
    opened = false;
    saveOpen(false);
    focusView = "canvas";
    epoch += 1;
    mount?.dispose();
    mount = null;
    pane.hidden = true;
    host.replaceChildren();
    toggle.setAttribute("aria-expanded", "false");
    endDrag();
    layout();
    toggle.focus();
  };
  const show = async ({ focus = true } = {}) => {
    opened = true;
    saveOpen(true);
    focusView = "canvas";
    const request = ++epoch;
    pane.hidden = false;
    toggle.setAttribute("aria-expanded", "true");
    layout();
    const loading = make("p", "canvas-notice", "Opening Canvas...");
    loading.setAttribute("role", "status");
    host.replaceChildren(loading);
    if (focus) close.focus();
    try {
      const render = await loadCanvas();
      if (disposed || !opened || request !== epoch) return;
      mount = render({ host, compact: true });
      if (suspended) mount.suspend();
    } catch (error) {
      if (disposed || !opened || request !== epoch) return;
      const retry = make("button", "button secondary", "Retry");
      retry.addEventListener("click", () => show({ focus: true }));
      host.replaceChildren(make("p", "inline-error", error?.message || "Canvas could not open."), retry);
    }
  };
  toggle.addEventListener("click", () => {
    if (opened && focusView === "chat" && !geometry.split && !geometry.stacked) setFocusView("canvas");
    else if (opened) hide();
    else show();
  });
  showChat.addEventListener("click", () => setFocusView("chat"));
  close.addEventListener("click", hide);
  pane.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !event.defaultPrevented) { event.preventDefault(); hide(); }
  });
  const observer = new ResizeObserver(layout);
  observer.observe(stage);
  layout();
  try {
    if (storage?.getItem?.("ar.chatCanvas.open") === "1") {
      void show({ focus: false });
    }
  } catch (_) {}
  return {
    toggle,
    setLayoutMode(mode) { setLayoutMode(mode, { persist: true, notify: false }); },
    onProductState() { mount?.onProductState?.(); },
    suspend() { suspended = true; mount?.suspend(); },
    resume() { suspended = false; mount?.resume(); },
    dispose() {
      disposed = true;
      epoch += 1;
      observer.disconnect();
      endDrag();
      mount?.dispose();
      conversation.inert = false;
    }
  };
}
