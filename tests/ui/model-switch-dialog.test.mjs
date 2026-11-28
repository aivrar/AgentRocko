import assert from "node:assert/strict";
import test from "node:test";
import {createModelSwitchDialog} from "../../src/agent_rocko/ui/model-switch-dialog.js";

class Element {
  constructor(tag) { Object.assign(this,{tag,children:[],listeners:{},attributes:{},isConnected:true,value:""}); }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children=nodes; }
  setAttribute(name,value) { this.attributes[name]=value; }
  addEventListener(name,callback) { this.listeners[name]=callback; }
  showModal() { this.open=true; }
  remove() { this.isConnected=false; }
}
const find=(node,match)=>match(node)?node:node.children.map(n=>find(n,match)).find(Boolean);
function fixture() {
  const original=globalThis.document;
  const body=new Element("body");
  globalThis.document={body,createElement:tag=>new Element(tag)};
  const calls=[],errors=[],selections=[];
  let fail=false,block=null,counter=0;
  const snapshot={capsule_id:"rocko",graph_revision:12,capsule_revision:2,selected_route_ref:null,
    observed_at_ns:"1792522247397811100",
    default_available:true,default_model:"current",routes:[{route_ref:"endpoint:next",model:"next",provider_id:"provider",context_tokens:16384}],
    existing_requests:[{request_id:"active",model:"current"}]};
  const api=createModelSwitchDialog({makeIdentity:prefix=>`${prefix}-${++counter}`,reportError:(...args)=>errors.push(args),onSelected:result=>selections.push(result),
    invoke:async(path,options)=>{
      calls.push({path,options});
      if(block) await block;
      if(options.method==="GET") return {...snapshot};
      if(fail) throw new Error("Response lost");
      return {capsule_id:"rocko",requested_route_ref:options.body.model_route_ref,selected_route_ref:options.body.model_route_ref,
        graph_revision:13,capsule_revision:3,restart_required:false};
    }});
  return {api,calls,errors,selections,body,snapshot,setFail:value=>{fail=value;},setBlock:value=>{block=value;},
    node:match=>find(body.children.at(-1),match),
    close(){api.dispose();globalThis.document=original;}};
}

test("account picker labels show chat reasoning, every catalog row and the current chat model", async () => {
  const f = fixture();
  try {
    const worker = "model-route:cli/opus", sonnet = "model-route:cli/claude";
    const provider_id = "anthropic.claude-sdk";
    Object.assign(f.snapshot, { default_model: "opus", default_display_model: "claude-opus-5-5",
      default_provider_id: provider_id, default_reasoning_effort: "high", default_route_ref: worker });
    f.snapshot.routes = [
      { route_ref: sonnet, model: "sonnet", provider_id, reasoning_effort: "medium", context_tokens: 32768, context_budget_source: "cli_setting" },
      { route_ref: worker, model: "claude-opus-5-5", provider_id, reasoning_effort: "high", context_tokens: 32768, context_budget_source: "cli_setting", recommended: true, shared_sign_in: "These models share one Claude sign-in." },
      { route_ref: "cli:fable", model: "fable", display_name: "Claude · Fable", provider_id, account_access: "not checked yet", shared_sign_in: "These models share one Claude sign-in." },
    ];
    await f.api.open("rocko", "Rocko");
    const select = f.node(n => n.tag === "select");
    assert.deepEqual(select.children.map(n => [n.value, n.textContent]), [
      ["", "Follow chat default"],
      [sonnet, "Claude · Sonnet · Reasoning: Medium"],
      [worker, "Claude · Opus 5.5 · Reasoning: High (your chat model) · Recommended for master"],
      ["cli:fable", "Claude · Fable · Reasoning: Default · not checked yet"],
    ]);
    assert.ok(f.node(n => n.tag === "p" && n.textContent === "These models share one Claude sign-in."));
    assert.match(select.children[0].title, /claude-opus-5-5/);
    assert.match(select.children[1].title, /anthropic\.claude-sdk.*32,768 token budget \(CLI setting\)/);
    assert.match(select.children[2].title, /32,768 token budget \(CLI setting\)/);
    select.value = sonnet; select.listeners.change();
    await f.node(n => n.textContent === "Use for next request").listeners.click();
    assert.equal(f.calls[1].options.body.model_route_ref, sonnet);
  } finally { f.close(); }
});

test("account labels distinguish reasoning levels and keep token budgets in tooltips",async()=>{
  const f=fixture();
  try{
    f.snapshot.routes=[
      {route_ref:"cli:high",recommended:true,shared_sign_in:"These models share one Grok sign-in.",account_access:"not checked yet",model:"grok-4.7",provider_id:"xai.grok-cli",context_tokens:131072,reasoning_effort:"high"},
      {route_ref:"cli:medium",model:"grok-4.7",provider_id:"xai.grok-cli",context_tokens:131072,reasoning_effort:"medium"},
      {route_ref:"cli:default",model:"configured-default",provider_id:"xai.grok-cli",context_tokens:32768,reasoning_effort:null}];
    await f.api.open("rocko","Rocko");
    const high=f.node(n=>n.tag==="option"&&n.value==="cli:high");
    const medium=f.node(n=>n.tag==="option"&&n.value==="cli:medium");
    assert.equal(high.textContent,"Grok · grok-4.7 · Reasoning: High · Recommended for master · not checked yet");
    assert.equal(medium.textContent,"Grok · grok-4.7 · Reasoning: Medium");
    assert.match(high.title,/xai\.grok-cli.*131,072 token budget/);
    assert.notEqual(high.textContent,medium.textContent);
    assert.equal(f.node(n=>n.tag==="option"&&n.value==="cli:default").textContent,"Grok · Account default · Reasoning: Default");
    assert.ok(f.node(n=>n.tag==="p"&&n.textContent.includes("a provider may not report its limit")));
    assert.ok(f.node(n=>n.tag==="p"&&n.textContent.includes("including repairs")
      &&n.textContent.includes("Keep reviewers independent")), "round and review effects appear before Save");
    assert.equal(f.calls.length,1); assert.equal(f.calls[0].options.method,"GET");
  }finally{f.close();}
});

test("context labels distinguish settings from loaded per-sequence and LM budgets",async()=>{
  const f=fixture();
  try{
    f.snapshot.routes=[
      ["local","loaded_per_sequence",4096,"loaded per sequence"],
      ["configured","configured_per_sequence",8192,"configured per sequence"],
      ["lm","lmstudio_per_prediction",16384,"LM Studio per prediction"],
      ["endpoint","endpoint_setting",1048576,"saved endpoint setting"],
      ["cli","cli_setting",131072,"CLI setting"],
      ["fixed","harness_setting",262144,"harness setting"]
    ].map(([route_ref,context_budget_source,context_tokens])=>({route_ref,model:route_ref,context_budget_source,context_tokens}));
    await f.api.open("rocko","Rocko");
    for(const [id,label] of [["local","loaded per sequence"],["configured","configured per sequence"],
      ["lm","LM Studio per prediction"],["endpoint","saved endpoint setting"],["cli","CLI setting"],["fixed","harness setting"]]){
      const option=f.node(n=>n.tag==="option"&&n.value===id);
      assert.ok(option.textContent.includes(`(${label})`));
    }
    assert.ok(f.node(n=>n.tag==="option"&&n.value==="local").textContent.includes("4,096"));
    assert.ok(f.node(n=>n.tag==="p"&&n.textContent.includes("not verified model maxima")));
    assert.equal(f.calls.length,1); assert.equal(f.calls[0].options.method,"GET");
  }finally{f.close();}
});


test("opening the picker is read only and one explicit selection affects the next request",async()=>{
  const f=fixture();
  try{
    await f.api.open("rocko","Rocko");
    assert.equal(f.calls.length,1); assert.equal(f.calls[0].options.method,"GET");
    const select=f.node(n=>n.tag==="select");
    const save=f.node(n=>n.textContent==="Use for next request");
    assert.equal(save.disabled,true);
    const feedback=f.node(n=>n.attributes.role==="status"); assert.match(feedback.textContent,/Existing work stays on current/);
    select.value="endpoint:next"; select.listeners.change();
    await save.listeners.click();
    const request=f.calls[1].options.body;
    assert.equal(request.capsule_id,"rocko"); assert.equal(request.model_route_ref,"endpoint:next");
    assert.equal(request.expected_graph_revision,12); assert.equal(request.expected_capsule_revision,2);
    assert.match(request.observed_at_ns,/^\d+$/); assert.match(feedback.textContent,/Running requests and rounds keep their model/);
    assert.equal(request.observed_at_ns,f.snapshot.observed_at_ns,"host time is reused without client clock assumptions");
    assert.equal(save.disabled,true);
    assert.equal(f.calls.filter(row=>/load|stop|shutdown/.test(row.path)).length,0);
    assert.equal(f.selections.length,1,'successful selection lets the parent refresh without another user action');
    assert.equal(f.selections[0].selected_route_ref,'endpoint:next');
  }finally{f.close();}
});

test("uncertain selection retries the exact command and revisions",async()=>{
  const f=fixture();
  try{
    await f.api.open("rocko","Rocko");
    const select=f.node(n=>n.tag==="select");select.value="endpoint:next";select.listeners.change();
    const save=f.node(n=>n.textContent==="Use for next request");
    f.setFail(true); await save.listeners.click();
    f.setFail(false);await save.listeners.click();
    assert.deepEqual(f.calls[1].options.body,f.calls[2].options.body);
    assert.equal(f.errors.length,1);
  }finally{f.close();}
});

test("closed or crossed-agent responses cannot enable a model mutation",async()=>{
  const f=fixture();
  try{
    let release;f.setBlock(new Promise(resolve=>{release=resolve;}));
    const pending=f.api.open("rocko","Rocko");f.api.dispose();release();await pending;
    assert.equal(f.calls.length,1);
    assert.equal(f.body.children.at(-1).isConnected,false);
  }finally{f.close();}
  const g=fixture();
  try{
    g.snapshot.capsule_id="someone-else";await g.api.open("rocko","Rocko");
    assert.equal(g.node(n=>n.textContent==="Use for next request").disabled,true);
    assert.equal(g.errors.length,1);
    assert.equal(g.calls.filter(c=>c.options.method==="POST").length,0);
  }finally{g.close();}
});

test("a narrow chat route shows both window sizes and cannot be selected", async () => {
  const f=fixture();
  try {
    f.snapshot.routes[0].chat_window_message="This model has 8,192 tokens, chat needs about 9,123.";
    await f.api.open("rocko","Rocko");
    const option=f.node(n=>n.tag==="option" && n.value==="endpoint:next");
    assert.equal(option.disabled,true); assert.match(option.textContent,/8,192 tokens, chat needs about 9,123/);
    const select=f.node(n=>n.tag==="select"); select.value=option.value; select.listeners.change();
    const save=f.node(n=>n.textContent==="Use for next request");
    assert.equal(save.disabled,true); await save.listeners.click(); assert.equal(f.calls.length,1);
  } finally { f.close(); }
});

test("a qualified local route cautions and stays selectable", async () => {
  const f=fixture();
  try {
    f.snapshot.routes[0].chat_window_caution="This model may be too small for chat: has 8,192 tokens, chat needs about 9,123.";
    await f.api.open("rocko","Rocko");
    const option=f.node(n=>n.tag==="option" && n.value==="endpoint:next");
    assert.ok(!option.disabled); assert.match(option.textContent,/may be too small for chat/);
    const select=f.node(n=>n.tag==="select"); select.value=option.value; select.listeners.change();
    const save=f.node(n=>n.textContent==="Use for next request"); assert.equal(save.disabled,false);
  } finally { f.close(); }
});
