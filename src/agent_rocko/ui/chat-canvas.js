// The split owns presentation only; Canvas keeps its existing scoped authority.
export function chatCanvasGeometry(available, preferred = 440) {
  const width = Math.max(0, Number(available) || 0);
  const maximum = Math.max(340, Math.min(800, width - 490));
  const numeric = preferred === null || preferred === "" ? NaN : Number(preferred);
  const requested = Number.isFinite(numeric) ? numeric : 440;
  return {
    split: width >= 850,
    minimum: 340,
    maximum,
    width: Math.round(Math.min(maximum, Math.max(340, requested)))
  };
}

export function mountChatCanvas({ stage, conversation, loadCanvas, openWorkspace, storage = null }) {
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
  // Focused mode shows one side at a time; "Show chat" hides the pane without disposing it.
  const showChat = make("button", "button secondary", "Show chat");
  showChat.type = "button";
  showChat.hidden = true;
  const expand = make("button", "button secondary", "Open full workspace");
  expand.type = "button";
  expand.addEventListener("click", openWorkspace);
  const close = make("button", "button secondary", "Close");
  close.type = "button";
  close.setAttribute("aria-label", "Close chat Canvas");
  head.append(title, showChat, expand, close);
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
  let preferred = 440;
  try { preferred = Number(storage?.getItem("ar.chatCanvas.width")) || 440; } catch (_) {}
  let opened = false;
  let focusView = "canvas";
  let disposed = false;
  let suspended = false;
  let mount = null;
  let epoch = 0;
  let drag = null;
  let geometry = chatCanvasGeometry(stage.clientWidth, preferred);
  const layout = () => {
    geometry = chatCanvasGeometry(stage.clientWidth, preferred);
    const focused = opened && !geometry.split;
    const chatView = focused && focusView === "chat";
    stage.classList.toggle("canvas-open", opened);
    stage.classList.toggle("canvas-split", opened && geometry.split);
    stage.classList.toggle("canvas-focused", focused && !chatView);
    pane.hidden = !opened || chatView;
    showChat.hidden = !focused;
    toggle.textContent = chatView ? "Back to Canvas" : "Side canvas";
    toggle.setAttribute("aria-expanded", String(opened && !chatView));
    stage.style.setProperty("--chat-canvas-width", `${geometry.width}px`);
    separator.hidden = !opened || !geometry.split;
    separator.setAttribute("aria-valuemin", String(geometry.minimum));
    separator.setAttribute("aria-valuemax", String(geometry.maximum));
    separator.setAttribute("aria-valuenow", String(geometry.width));
    separator.setAttribute("aria-valuetext", `${geometry.width} pixels`);
    conversation.inert = focused && !chatView;
  };
  const setFocusView = (view) => {
    focusView = view;
    layout();
    (view === "chat" ? toggle : showChat).focus();
  };
  const saveWidth = () => {
    try { storage?.setItem("ar.chatCanvas.width", String(preferred)); } catch (_) {}
  };
  const endDrag = () => {
    if (drag !== null) saveWidth();
    drag = null;
    stage.classList.remove("canvas-resizing");
  };
  separator.addEventListener("pointerdown", (event) => {
    if (event.button !== 0) return;
    event.preventDefault();
    separator.focus();
    drag = { x: event.clientX, width: geometry.width };
    separator.setPointerCapture(event.pointerId);
    stage.classList.add("canvas-resizing");
  });
  separator.addEventListener("pointermove", (event) => {
    if (drag === null) return;
    preferred = chatCanvasGeometry(stage.clientWidth, drag.width + drag.x - event.clientX).width;
    layout();
  });
  separator.addEventListener("pointerup", endDrag);
  separator.addEventListener("lostpointercapture", endDrag);
  separator.addEventListener("pointercancel", endDrag);
  separator.addEventListener("keydown", (event) => {
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
    event.preventDefault();
    preferred = event.key === "Home" ? geometry.minimum : event.key === "End" ? geometry.maximum
      : geometry.width + (event.key === "ArrowLeft" ? 1 : -1) * (event.shiftKey ? 50 : 20);
    preferred = chatCanvasGeometry(stage.clientWidth, preferred).width;
    layout();
    saveWidth();
  });
  const hide = () => {
    opened = false;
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
  const show = async () => {
    opened = true;
    focusView = "canvas";
    const request = ++epoch;
    pane.hidden = false;
    toggle.setAttribute("aria-expanded", "true");
    layout();
    const loading = make("p", "canvas-notice", "Opening Canvas...");
    loading.setAttribute("role", "status");
    host.replaceChildren(loading);
    close.focus();
    try {
      const render = await loadCanvas();
      if (disposed || !opened || request !== epoch) return;
      mount = render({ host, compact: true });
      if (suspended) mount.suspend();
    } catch (error) {
      if (disposed || !opened || request !== epoch) return;
      const retry = make("button", "button secondary", "Retry");
      retry.addEventListener("click", show);
      host.replaceChildren(make("p", "inline-error", error?.message || "Canvas could not open."), retry);
    }
  };
  toggle.addEventListener("click", () => {
    if (opened && focusView === "chat" && !geometry.split) setFocusView("canvas");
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
  return {
    toggle,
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
