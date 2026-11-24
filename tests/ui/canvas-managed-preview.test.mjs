import assert from "node:assert/strict";
import test from "node:test";
import { createManagedPreview, renderWebBundleHandoff,previewProgressText,previewControlActions } from "../../src/agent_rocko/ui/canvas-managed-preview.js";
test('preview controls offer appropriate actions, including focusable main containers',()=>{
  assert.deepEqual(previewControlActions({role:'main',kind:'interactive'}),['press']);
  assert.deepEqual(previewControlActions({role:'button'}),['click','press']);
  assert.ok(previewControlActions({role:'textbox'}).includes('fill'));
  assert.ok(previewControlActions({role:'checkbox'}).includes('uncheck'));
  assert.ok(previewControlActions({role:'combobox'}).includes('select_option'));
});
test('preview progress names reported stages without fabricating percent completion',()=>{
  assert.match(previewProgressText({stage:'starting_browser'},7.9),/Starting the preview browser.*7s/);
  assert.match(previewProgressText({stage:'opening_app'},12),/Opening the saved app/);
  assert.doesNotMatch(previewProgressText({stage:'unknown'},2),/%|complete|finished/);
});

class Element {
  constructor(tag) { Object.assign(this, { tag, children: [], attributes: {}, listeners: {}, dataset: {}, isConnected: true }); }
  set textContent(text) { this.text = String(text); this.children = []; }
  get textContent() { return (this.text || "") + this.children.map(child => child.textContent).join(""); }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  setAttribute(name, value) { this.attributes[name] = value; }
  removeAttribute(name) { delete this.attributes[name]; if (name === "src") delete this.src; }
  addEventListener(name, listener) { this.listeners[name] = listener; }
}
function find(node, test) { return test(node) ? node : node.children.map(n => find(n, test)).find(Boolean); }
function fixture() {
  const old = [globalThis.document, globalThis.setTimeout, globalThis.clearTimeout];
  globalThis.document = { createElement: tag => new Element(tag), visibilityState: "visible" };
  let sequence = 0; const timers = new Map();
  globalThis.setTimeout = callback => { timers.set(++sequence, callback); return sequence; };
  globalThis.clearTimeout = id => timers.delete(id);
  const calls = [], errors = [];
  const identity = { canvas_id: "canvas", artifact_id: `sha256:${"a".repeat(64)}`, preview_id: "preview" };
  let lookup = false, block = null, failed = false,loseOpen = false,staleNext=false;
  const api = createManagedPreview({ reportError: (...args) => errors.push(args), invoke: async (path, options) => {
    calls.push({ path, ...options });
    if (block) await block;
    if (failed) throw Object.assign(new Error("Preview expired"), { status: 409 });
    const action = options.body.action;
    if(action==='preview.interact'&&staleNext){staleNext=false;throw Object.assign(new Error('semantic browser reference is stale'),{code:'browser.stale_reference',status:404});}
    if(action==='preview.open'&&loseOpen){lookup=true;throw Object.assign(new Error('timed out'),{code:'ui.request_timeout'});}
    if (action === "preview.lookup" && !lookup) return { ...identity, state: "closed" };
    if (action === "preview.open" || action === "preview.lookup") return { ...identity, state: "ready" };
    if (action === "preview.view") return { ...identity, snapshot: { nodes: [{ ref: "ref-1", name: "Launch", role: "textbox", kind: "interactive" }, { ref: "ref-main", name: "Play area", role: "main", kind: "semantic" }] } };
    if (action === "preview.frame") return { ...identity, frame: "data:image/png;base64,aGVsbG8=", snapshot: { nodes: [{ ref: "ref-1", name: "Launch", role: "textbox", kind: "interactive" }, { ref: "ref-main", name: "Play area", role: "main", kind: "semantic" }] } };
    if (action === "preview.close") return { closed: true, clean: true };
    return { ...identity, interaction: { refs_invalidated: true } };
  }});
  return { api, calls, errors, timers, identity,
    render: () => api.render({ reference_id: identity.artifact_id }, identity.canvas_id),
    lookup: () => { lookup = true; }, fail: () => { failed = true; },
    loseOpen:()=>{loseOpen=true;},
    staleNext:()=>{staleNext=true;},
    block: promise => { block = promise; },
    async tick() { const entry = timers.entries().next().value; assert.ok(entry); timers.delete(entry[0]); await entry[1](); },
    close() { api.dispose(); [globalThis.document, globalThis.setTimeout, globalThis.clearTimeout] = old; }
  };
}

test("manual Canvas preview opens, observes, operates a typed control and closes the same session", async () => {
  const f = fixture();
  try {
    const panel = f.render(); assert.equal(f.calls.length, 0);
    await find(panel, n => n.tag === "button" && n.textContent === "Open app preview").listeners.click();
    assert.deepEqual(f.calls.map(c => c.body.action), ["preview.lookup", "preview.open", "preview.view", "preview.frame"]);
    const controls = find(panel, n => n.tag === "details" && n.textContent.includes("Buttons, fields and hotkeys"));
    controls.open = true; controls.listeners.toggle();
    const action = find(panel, n => n.attributes["aria-label"] === "Action for Launch"); action.value = "fill";
    const value = find(panel, n => n.attributes["aria-label"] === "Value for Launch"); value.value = "Pilot";
    await find(panel, n => n.tag === "button" && n.textContent === "Enter text").listeners.click();
    const performed = f.calls.find(c => c.body.action === "preview.interact");
    assert.equal(find(panel, n => n.tag === "details" && n.textContent.includes("Buttons, fields and hotkeys")).open, true);
    assert.deepEqual(performed.body, { action: "preview.interact", ...f.identity, ref: "ref-1", interaction: "fill", text: "Pilot" });
    await find(panel, n => n.textContent === "Close app preview" && n.tag === "button").listeners.click();
    assert.ok(find(panel, n => n.textContent === "Open app preview" && n.tag === "button"));
    assert.equal(f.errors.length, 0);
  } finally { f.close(); }
});

test("visible Canvas discovers the model's existing preview without starting a new one", async () => {
  const f = fixture();
  try {
    const panel = f.render(); f.lookup(); await f.tick();
    assert.deepEqual(f.calls.map(c => c.body.action), ["preview.lookup", "preview.frame"], "watching does not replace the model's semantic refs");
    await f.tick(); assert.equal(f.calls.at(-1).body.action, "preview.frame");
    assert.ok(find(panel, n => n.tag === "img").src.startsWith("data:image/png;base64,"));
    assert.equal(f.calls.filter(c => c.path === "/canvases/actions").length, 0);
    f.api.suspend(); assert.equal(f.timers.size, 0);
  } finally { f.close(); }
});
test('lost open response reconnects by read-only lookup without submitting a second open',async()=>{
  const f=fixture();
  try {
    const panel=f.render();f.loseOpen();
    await find(panel,n=>n.tag==='button'&&n.textContent==='Open app preview').listeners.click();
    assert.equal(f.calls.filter(c=>c.body.action==='preview.open').length,1);
    assert.equal(f.calls.filter(c=>c.body.action==='preview.lookup').length,2);
    assert.equal(panel.dataset.state,'live');
    assert.ok(find(panel,n=>n.tag==='img').src.startsWith('data:image/png;base64,'));
    assert.equal(f.errors.length,0);
  } finally {f.close();}
});
test('stale app controls refresh once without repeating the user action',async()=>{
  const f=fixture();
  try {
    const panel=f.render();await find(panel,n=>n.tag==='button'&&n.textContent==='Open app preview').listeners.click();
    f.staleNext();
    await find(panel,n=>n.tag==='button'&&n.textContent==='Enter text').listeners.click();
    assert.equal(f.calls.filter(c=>c.body.action==='preview.interact').length,1);
    assert.equal(f.calls.filter(c=>c.body.action==='preview.view').length,2);
    assert.equal(panel.dataset.state,'live');
    assert.match(find(panel,n=>n.attributes.role==='status').textContent,/Controls were refreshed/);
    assert.equal(f.errors.length,0);
  } finally {f.close();}
});

test("refresh failure stops polling, hidden windows do no frame work, and disposal tolerates late replies", async () => {
  const f = fixture();
  try {
    const panel = f.render(); globalThis.document.visibilityState = "hidden"; await f.tick();
    assert.equal(f.calls.length, 0);
    globalThis.document.visibilityState = "visible"; f.lookup(); await f.tick();
    f.fail(); await f.tick(); assert.equal(f.timers.size, 0); assert.match(panel.textContent, /expired/);
    assert.ok(find(panel, n => n.tag === "button" && n.textContent === "Open app preview"), "expiry offers a fresh open instead of retrying a dead session forever");
  } finally { f.close(); }
  const second = fixture();
  try {
    const panel = second.render(); let release; second.block(new Promise(resolve => { release = resolve; }));
    const pending = find(panel, n => n.tag === "button" && n.textContent === "Open app preview").listeners.click();
    second.api.dispose(); release(); await pending;
    assert.equal(second.calls.length, 1, "late open must not observe or interact in a different Canvas");
  } finally { second.close(); }
});

test("inactive preview has no broken image or duplicate heading and discovers a late model start", async () => {
  const f = fixture();
  try {
    const panel = f.render();
    assert.equal(find(panel, n => n.tag === "img").hidden, true);
    assert.equal(find(panel, n => n.tag === "h3"), undefined);
    assert.equal(panel.dataset.state, "connecting");
    for (let i = 0; i < 35; i++) await f.tick();
    assert.equal(f.calls.length, 35);
    assert.equal(f.calls.filter(c => c.path === "/canvases/actions").length, 0);
    f.lookup(); await f.tick();
    assert.equal(find(panel, n => n.tag === "img").hidden, false);
    assert.equal(panel.dataset.state, "live");
    const value = find(panel, n => n.attributes["aria-label"] === "Value for Launch");
    value.value = "my pending input";
    await f.tick();
    assert.equal(find(panel, n => n.attributes["aria-label"] === "Value for Launch"), value);
    assert.equal(value.value, "my pending input", "watching does not discard an unfinished form edit");
    assert.equal(f.calls.filter(c => c.body.action === "preview.view").length, 0);
  } finally { f.close(); }
});

test("discovery is bounded and an expired frame is hidden with the real error preserved", async () => {
  const f = fixture();
  try {
    const panel = f.render();
    for (let i = 0; i < 90; i++) await f.tick();
    assert.equal(f.timers.size, 0);
    assert.match(panel.textContent, /No running preview/);
    assert.equal(panel.dataset.state, "closed");
  } finally { f.close(); }
  const g = fixture();
  try {
    const panel = g.render(); g.lookup(); await g.tick();
    g.fail(); await g.tick();
    assert.equal(find(panel, n => n.tag === "img").hidden, true);
    assert.equal(panel.dataset.state, "error");
    assert.match(panel.textContent, /expired/);
    assert.equal(g.timers.size, 0);
  } finally { g.close(); }
});

test("editing manual bundle selections invalidates inspection before publication", () => {
  const f = fixture();
  try {
    let effects = 0;
    const draft = { open: true, experimentId: "copy", paths: "index.html\ngame.js", entrypoint: "index.html", files: [{ path: "index.html", sha256: "a".repeat(64) }] };
    const form = renderWebBundleHandoff({ draft, busy: false, inspect: () => effects++, publish: () => effects++, onError: assert.fail });
    assert.equal(effects, 0);
    const entry = find(form, n => n.attributes["aria-label"] === "HTML entrypoint"); entry.value = "other.html"; entry.listeners.input();
    assert.equal(draft.files, null);
    assert.equal(find(form, n => n.tag === "button" && n.textContent === "Add app preview to Canvas").disabled, true);
  } finally { f.close(); }
});

test("the optional app name preserves file inspection and labels the shared image", () => {
  const f = fixture();
  try {
    const files = [{path:"index.html",sha256:"a".repeat(64)}];
    const draft = {open:true,label:"",experimentId:"copy",paths:"index.html",entrypoint:"index.html",files};
    const form = renderWebBundleHandoff({draft,busy:false,inspect:assert.fail,publish:assert.fail,onError:assert.fail});
    const name = find(form,n=>n.attributes["aria-label"]==="App name (optional)");
    name.value="Focus timer";name.listeners.input();
    assert.equal(draft.label,"Focus timer");assert.equal(draft.files,files);
    assert.equal(find(form,n=>n.tag==="button"&&n.textContent==="Add app preview to Canvas").disabled,false);
    const panel = f.api.render({reference_id:f.identity.artifact_id,label:"Focus timer"},f.identity.canvas_id);
    const image = find(panel,n=>n.tag==="img");
    assert.equal(image.alt,"Focus timer");
    assert.match(image.attributes["aria-label"],/Focus timer; focus for page keyboard shortcuts/);
  } finally {f.close();}
});

test("focused preview forwards supported page hotkeys without stealing form or app navigation keys", async () => {
  const f = fixture();
  try {
    const panel = f.render(); f.lookup(); await f.tick();
    const image = find(panel, n => n.tag === "img"); let prevented = 0;
    await image.listeners.keydown({ key: "m", preventDefault() { prevented++; }, stopPropagation() {} });
    assert.deepEqual(f.calls.find(c => c.body.action === "preview.interact").body,
      { action: "preview.interact", ...f.identity, ref: "ref-main", interaction: "press", key: "m" });
    assert.equal(prevented, 1);
    const count = f.calls.length;
    for (const event of [{ key: "Tab" }, { key: "m", ctrlKey: true }, { key: "m", altKey: true }]) {
      image.listeners.keydown({ ...event, preventDefault() { assert.fail("App navigation must stay with the app"); } });
    }
    assert.equal(f.calls.length, count);
  } finally { f.close(); }
});
