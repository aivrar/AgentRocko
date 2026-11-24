// Source332a (items 4 and 5): the CLI page says why a login is held and until when, and Claude's limit use.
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
  querySelectorAll() {return [];}
}
const flush=()=>new Promise(resolve=>setImmediate(resolve));
const row={route_ref:"model-route:cli/claude",state:"ready",context_tokens:200000,available_capacity:0,capacity:1,
  global_resource_limit:2};
const snapshot=status=>({config:{enabled:false,listen_address:"172.20.1.2",public_host:""},local_url:"http://127.0.0.1:10520",
  public_url:null,openai_base_url:"http://127.0.0.1:10520/v1",port:10520,state:"disabled",network_addresses:["172.20.1.2"],
  windows_forwarding_required:true,available_scopes:["models:invoke"],
  cli:{routes:[{id:"claude",transport:"claude_agent_sdk",profile:"worker",model:"sonnet",context_tokens:null,
    capacity:1,timeout_seconds:null,reasoning_effort:""}],status}});

async function shown(status) {
  const previous=globalThis.document;globalThis.document={createElement:t=>new Node(t)};
  try {
    const panel=createServerAccessPanel({client:{invoke:async()=>snapshot(status)}});await flush();
    return panel.element.textContent;
  } finally {globalThis.document=previous;}
}

test("a held CLI login says why and until when, with Claude's limit use",async()=>{
  const text=await shown([{...row,held_note:"out (allowance used) until Thu 09:00",
    account_note:"5-hour limit reached, resets 14:00; 40% of the weekly limit used, resets Thu 09:00"}]);
  assert.match(text,/login checked on request; out \(allowance used\) until Thu 09:00; 5-hour limit reached, resets 14:00; 40% of the weekly limit used, resets Thu 09:00\./);
});

test("a login with nothing known says nothing more",async()=>{
  const text=await shown([row]);
  assert.match(text,/login checked on request\./);
  assert.doesNotMatch(text,/undefined|until/);
});
