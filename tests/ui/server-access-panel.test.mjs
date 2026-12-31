import test from "node:test";
import assert from "node:assert/strict";
import {createServerAccessPanel} from "../../src/agent_rocko/ui/server-access-panel.js";

class Node {
  constructor(tag) {this.tagName=tag;this.children=[];this.listeners={};this.dataset={};this._text="";}
  set textContent(v) {this._text=String(v);this.children=[];}
  get textContent() {return this._text+this.children.map(n=>n.textContent).join("");}
  append(...nodes) {this.children.push(...nodes);}
  replaceChildren(...nodes) {this._text="";this.children=nodes;}
  addEventListener(name,run) {this.listeners[name]=run;}
  setAttribute() {}
  querySelectorAll() {return all(this,n=>["input","select","textarea"].includes(n.tagName));}
}
function all(root,match) {return [root,...root.children.flatMap(n=>all(n,()=>true))].filter(match);}
function button(root,label) {const node=all(root,n=>n.tagName==="button"&&n.textContent===label)[0];assert.ok(node,label);return node;}
function change(root,label,value) {
  const wrapper=all(root,n=>n.tagName==="label"&&n.children[0]?.textContent===label)[0];assert.ok(wrapper,label);
  const node=wrapper.children[1];node.value=value;(node.listeners.input||node.listeners.change)();
}
const flush=()=>new Promise(resolve=>setImmediate(resolve));
const snapshot=()=>({config:{enabled:false,listen_address:"172.20.1.2",public_host:""},local_url:"http://127.0.0.1:10520",
  public_url:null,openai_base_url:"http://127.0.0.1:10520/v1",port:10520,state:"disabled",network_addresses:["172.20.1.2"],
  windows_forwarding_required:true,available_scopes:["models:invoke","system:read","capabilities:read","vme:render"],
  cli:{routes:[{id:"codex",transport:"codex_cli",profile:"worker",model:"configured-default",context_tokens:32768,
    capacity:1,timeout_seconds:180,reasoning_effort:""}],status:[]}});

test("client tokens require an explicit action and disappear when dismissed",async()=>{
  const previous=globalThis.document;globalThis.document={createElement:t=>new Node(t)};
  const calls=[];const data=snapshot();
  const client={invoke:async(path,options)=>{
    calls.push({path,...options});
    if(path==="/server")return data;
    if(options.body.action==="list")return {clients:[]};
    if(options.body.action==="issue")return {bearer_token:"fixture-issued-once"};
    throw Error("unexpected operation");
  }};
  try {
    const panel=createServerAccessPanel({client,mode:"clients"});await flush();
    assert.equal(calls.filter(c=>c.body?.action==="issue").length,0);
    assert.equal(calls.find(c=>c.body?.action==="list").readOnly,true);
    change(panel.element,"Client name / ID","editor.app");
    await button(panel.element,"Create client token").listeners.click();
    const issued=calls.filter(c=>c.body?.action==="issue");assert.equal(issued.length,1);
    assert.deepEqual(issued[0].body.scopes,["models:invoke","system:read","capabilities:read"]);
    assert.equal(issued[0].body.credential_id,"editor.app");assert.equal(issued[0].body.confirmed,true);
    assert.equal(issued[0].body.expires_seconds,30*86400);
    assert.equal(all(panel.element,n=>n.tagName==="textarea")[0].value,"fixture-issued-once");
    button(panel.element,"Dismiss token").listeners.click();
    assert.equal(all(panel.element,n=>n.tagName==="textarea").length,0);
    assert.ok(!JSON.stringify(calls).includes("fixture-issued-once"));
    const issue = async value => {
      change(panel.element,"Expires after days (0 means no expiry)",value);
      await button(panel.element,"Create client token").listeners.click();
    };
    for(const value of [""," ","invalid","-1","1.5","367","1e-999"]) {
      await issue(value);
      assert.match(panel.element.textContent,/whole number of days/);
    }
    assert.equal(calls.filter(c=>c.body?.action==="issue").length,1);
    await issue("0");
    assert.deepEqual(calls.filter(c=>c.body?.action==="issue").map(c=>c.body.expires_seconds),[30*86400,0]);
  } finally {globalThis.document=previous;}
});

test("network and CLI forms build explicit typed requests using actual server addresses",async()=>{
  const previous=globalThis.document;globalThis.document={createElement:t=>new Node(t)};
  const calls=[];const data=snapshot();
  const client={invoke:async(path,options)=>{
    calls.push({path,...options});
    if(path==="/server")return structuredClone(data);
    if(options.body.action==="windows.addresses")return {addresses:["192.168.1.50"]};
    if(options.body.action==="network.configure"){data.config=options.body.config;return {};}
    if(options.body.action==="configure"){data.cli.routes=options.body.routes;return {};}
    throw Error("unexpected operation");
  }};
  try {
    const panel=createServerAccessPanel({client});await flush();
    assert.match(panel.element.textContent,/10520/);assert.doesNotMatch(panel.element.textContent,/10190/);
    await button(panel.element,"Find Windows network IP").listeners.click();
    change(panel.element,"Access","on");
    await button(panel.element,"Apply network settings").listeners.click();
    assert.deepEqual(calls.find(c=>c.body?.action==="network.configure").body.config,
      {enabled:true,listen_address:"172.20.1.2",public_host:"192.168.1.50"});
    change(panel.element,"Model ID or configured-default","chosen-model");
    const contextBox=all(panel.element,n=>n.tagName==="label"&&n.children[0]?.textContent==="Working context tokens")[0].children[1];
    assert.equal(contextBox.placeholder,"Automatic (32768)");  // Source276: the value in use, shown when empty
    change(panel.element,"Working context tokens","");change(panel.element,"Shared profile capacity","2");
    await button(panel.element,"Save CLI routes").listeners.click();
    const body=calls.find(c=>c.body?.action==="configure").body;
    assert.equal(body.routes[0].model,"chosen-model");
    // Source276: an emptied box is automatic (null), never 0; a typed number stays a number; untouched stays.
    assert.equal(body.routes[0].context_tokens,null);assert.equal(body.routes[0].capacity,2);
    assert.equal(body.routes[0].timeout_seconds,180);
    assert.equal(body.confirmed,true);
    assert.equal(calls.filter(c=>c.body?.action==="windows.apply").length,0);
  } finally {globalThis.document=previous;}
});

test("automatic models checkbox saves only its account and preserves route drafts", async () => {
  const previous = globalThis.document;
  globalThis.document = {createElement: t => new Node(t)};
  const data = snapshot(), writes = [];
  const label = "Add this account's models automatically";
  data.cli.accounts = {codex_cli: {label, automatic: true}, "grok_cli/reviewer": {label, automatic: true}};
  const extra = {...data.cli.routes[0], id: "grok-model", transport: "grok_cli", profile: "reviewer", model: "grok"};
  data.cli.routes.push(extra);
  const client = {invoke: async (path, {body}) => {
    if (path === "/server") return structuredClone(data);
    assert.equal(path, "/server/cli");
    writes.push(body);
    data.cli.accounts[body.account].automatic = body.automatic;
    data.cli.routes = [data.cli.routes[0], ...(body.automatic ? [extra] : [])];
    return structuredClone(data.cli);
  }};
  try {
    const panel = createServerAccessPanel({client}); await flush();
    const checkbox = name => all(panel.element, n => n.tagName === "label" && n.textContent === name + " · " + label)[0].children[1];
    change(panel.element, "Model ID or configured-default", "draft-model");
    for (const automatic of [false, true]) {
      const toggle = checkbox("Grok (reviewer)");
      assert.equal(toggle.type, "checkbox");
      assert.equal(toggle.checked, !automatic);
      toggle.checked = automatic; await toggle.listeners.change();
      assert.deepEqual(writes.at(-1), {action: "configure", confirmed: true, account: "grok_cli/reviewer", automatic});
      assert.equal(checkbox("Codex").checked, true);
      assert.equal(checkbox("Grok (reviewer)").checked, automatic);
      assert.equal(all(panel.element, n => n.tagName === "legend" && n.textContent === extra.id).length, Number(automatic));
      assert.ok(all(panel.element, n => n.tagName === "input" && n.value === "draft-model").length);
    }
    assert.equal(writes.length, 2);
  } finally { globalThis.document = previous; }
});
