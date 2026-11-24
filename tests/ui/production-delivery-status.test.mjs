import test from "node:test";
import assert from "node:assert/strict";
import {VMEClient} from "../../src/agent_rocko/ui/vme-client.js";
import {createCreatorProductionPanel} from "../../src/agent_rocko/ui/creator-production-panel.js";

const delivery = state => ({schema_version:1,production_id:"one",root_id:"root-one",occurrence_id:"b".repeat(64),
  request_id:["not_published","unconfirmed","stale"].includes(state)?null:"production-stage-one",
  project_revision:1,project_change_token:"named:sha256:"+"c".repeat(24),state,reason:state==="blocked"?"continuation_expired":null});
const result = state => ({production_id:"one",project:{kind:"named",name:"Film"},state:"awaiting_review",active:false,
  stage:"review",receipts:{},review_token:"a".repeat(64),review:{project:{kind:"named",name:"Film"},revision:1,
    change_token:"named:sha256:"+"c".repeat(24),render_requested:true},
  automatic_continuation:{enrolled:true,stop_requested:false,delivery:delivery(state)}});

test("client validates diagnostic identity and reason, preserving legacy responses", async () => {
  let response=result("blocked");const client=new VMEClient({invoke:async()=>response});
  assert.equal((await client.productionAction({action:"status",production_id:"one"})).automatic_continuation.delivery.state,"blocked");
  const valid=response;
  for (const patch of [{production_id:"other"},{schema_version:true},{reason:"raw exception/path"},{project_revision:true},
    {project_change_token:"named:sha256:"+"d".repeat(24)},{request_id:null},{state:"successful"},{secret:"hidden"}]) {
    response={...valid,automatic_continuation:{...valid.automatic_continuation,delivery:{...valid.automatic_continuation.delivery,...patch}}};
    await assert.rejects(client.productionAction({action:"status",production_id:"one"}),/invalid/);
  }
  response={...valid};delete response.automatic_continuation;
  assert.deepEqual(await client.productionAction({action:"status",production_id:"one"}),response);
  response={...valid,automatic_continuation:{enrolled:true,stop_requested:false}};
  assert.deepEqual(await client.productionAction({action:"status",production_id:"one"}),response);
});

class Node {
  constructor(tag){this.tagName=tag;this.children=[];this.events={};this.textContent="";}
  append(...nodes){this.children.push(...nodes);}
  replaceChildren(...nodes){this.children=nodes;}
  setAttribute(name,value){this[name]=value;}
  addEventListener(name,fn){this.events[name]=fn;}
  querySelectorAll(){return [];}
}
const text=node=>[node.textContent,...node.children.map(text)].join(" ");

async function mounted(task, first=result("pending")) {
  const old={document:globalThis.document,setTimeout:globalThis.setTimeout,clearTimeout:globalThis.clearTimeout};
  const timers=new Map();let next=0,reads=0,signal=null,response=first;
  globalThis.document={createElement:tag=>new Node(tag)};
  globalThis.setTimeout=(fn)=>{timers.set(++next,fn);return next;};
  globalThis.clearTimeout=id=>timers.delete(id);
  const state={result:first};
  const panel=createCreatorProductionPanel({client:{productionAction:async(_request,options)=>{
    reads++;signal=options.signal;if(response instanceof Error)throw response;return response;}},speechClient:{},
    getProduction:()=>({shots:[]}),getName:()=>"Film",state,makeIdentity:()=>"one",openProject:()=>{}});
  const tick=async()=>{const entry=timers.entries().next().value;assert.ok(entry,"observer scheduled");timers.delete(entry[0]);await entry[1]();};
  try{await task({panel,state,timers,tick,setResponse:value=>{response=value;},reads:()=>reads,signal:()=>signal});}
  finally{panel.dispose();Object.assign(globalThis,old);}
}

test("inactive checkpoint observes a later block and then stops", async()=>mounted(async s=>{
  s.setResponse(result("blocked"));await s.tick();
  assert.match(text(s.panel.element),/Automatic continuation is blocked.*continuation time expired/);
  assert.equal(s.reads(),1);assert.equal(s.timers.size,0);
}));

test("unresolved checkpoint observer is bounded even when enrollment persists", async()=>mounted(async s=>{
  for(let i=0;i<20;i++)await s.tick();
  assert.equal(s.reads(),20);assert.equal(s.timers.size,0);
}));

test("changed checkpoint, lost authorization and disposal stop observation", async()=>{
  await mounted(async s=>{const changed=result("pending");changed.automatic_continuation.delivery.occurrence_id="d".repeat(64);
    s.setResponse(changed);await s.tick();assert.equal(s.timers.size,0);});
  await mounted(async s=>{s.setResponse(new Error("Read permission expired"));await s.tick();assert.equal(s.timers.size,0);
    assert.match(text(s.panel.element),/Read permission expired/);});
  await mounted(async s=>{await s.tick();s.panel.dispose();assert.equal(s.timers.size,0);assert.equal(s.signal().aborted,true);});
});

test("stale or unconfirmed delivery and unenrolled legacy results do not poll", async()=>{
  for(const state of ["stale","unconfirmed"])await mounted(async s=>assert.equal(s.timers.size,0),result(state));
  const legacy=result("pending");delete legacy.automatic_continuation;
  await mounted(async s=>assert.equal(s.timers.size,0),legacy);
});

test("host interruption is validated and displayed without a user Stop claim", async()=>{
  const response=result("indeterminate");response.automatic_continuation.delivery.reason="host_interrupted";
  const client=new VMEClient({invoke:async()=>response});
  assert.equal((await client.productionAction({action:"status",production_id:"one"})).automatic_continuation.stop_requested,false);
  await mounted(async s=>{assert.match(text(s.panel.element),/host stopped.*not marked as your Stop.*not rerun/);
    assert.equal(s.timers.size,0);},response);
});
