import assert from "node:assert/strict";
import test from "node:test";
import {webcrypto} from "node:crypto";
import {createHostedMediaPanel} from "../../src/agent_rocko/ui/hosted-media-panel.js";
if (!globalThis.crypto) globalThis.crypto = webcrypto;

class Node {
  constructor(tag, className, text = "") { Object.assign(this, {tag, className, _text: text, children: [], listeners: {}, attributes: {}, value: ""}); }
  set textContent(text) { this._text = text; this.children = []; }
  get textContent() { return this._text + this.children.map(c => c.textContent).join(""); }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  setAttribute(key, value) { this.attributes[key] = value; }
  addEventListener(key, handler) { this.listeners[key] = handler; }
}
function find(root, predicate) { if (predicate(root)) return root; for (const child of root.children) { const value = find(child, predicate); if (value) return value; } return null; }
const field = (root, name) => find(root, n => n.attributes["aria-label"] === name);
const button = (root, name) => find(root, n => n.tag === "button" && n.textContent === name);
const flush = () => new Promise(resolve => setImmediate(resolve));
const spec = {type: "integer", minimum: 1, maximum: 4, default: 1};
const caps = {schema_version: 1, available: true, credentials: [{provider:"xai", credential_ref:"xai:test", nickname:"test"}], providers: [
  {id:"xai", title:"xAI", image:{models:["image"],default_model:"image",modes:["generate","edit"],settings:{count:spec}},
    video:{models:["video"],default_model:"video",modes:["generate","edit","extend"],settings:{duration:spec},mode_setting_keys:{edit:[],extend:["duration"]},mode_settings:{extend:{duration:{...spec,minimum:2,maximum:10,default:6}}}}}]};

test('lost submission retries the same billing identity, explicit confirmation is required, and closed views do not poll', async () => {
  const writes = [], reads = [];
  const panel = createHostedMediaPanel((...args) => new Node(...args), {invoke: async (_path, {body}) => {
    if (body.action === "submit") { writes.push(body); if (writes.length === 1) throw new Error("Response lost"); return {operation:{operation_id:"saved",message:"Submitted"}}; }
    reads.push(body.action); return body.action === "capabilities" ? caps : {jobs:[]};
  }});
  try {
    const root = panel.element;
    assert.deepEqual(reads, []);
    root.open = true; root.listeners.toggle(); await flush();
    field(root,"Prompt").value = "Generate a rocket";
    button(root,"Generate").listeners.click(); await flush();
    assert.equal(writes.length,0);
    field(root,"Allow provider charges").checked = true;
    button(root,"Generate").listeners.click(); await flush();
    button(root,"Generate").listeners.click(); await flush();
    assert.equal(writes.length,2); assert.deepEqual(writes[0],writes[1]);
    assert.equal(field(root,"Allow provider charges").checked,false);
    assert.ok(button(root,"Generate again"));
    panel.suspend(); const count = reads.length;
    button(root,"Refresh keys & jobs").listeners.click(); await flush();
    assert.equal(reads.length,count);
  } finally { panel.dispose(); }
});

test('video edit and extension expose only effective controls and preserve the prompt', async () => {
  const panel = createHostedMediaPanel((...args) => new Node(...args), {invoke: async (_path,{body}) => body.action === "capabilities" ? caps : {jobs:[]}});
  try {
    const root=panel.element; root.open=true; root.listeners.toggle(); await flush();
    field(root,"Prompt").value="Keep this draft";
    field(root,"Media type").value="video"; field(root,"Media type").listeners.change();
    field(root,"Mode").value="edit"; field(root,"Mode").listeners.change();
    assert.equal(field(root,"Duration (seconds)"),null);
    field(root,"Mode").value="extend"; field(root,"Mode").listeners.change();
    assert.equal(field(root,"Duration (seconds)").value,6);
    assert.equal(field(root,"Duration (seconds)").max,10);
    assert.equal(field(root,"Prompt").value,"Keep this draft");
  } finally { panel.dispose(); }
});
