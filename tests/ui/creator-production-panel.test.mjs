import test from "node:test";
import assert from "node:assert/strict";
import {creatorProductionPlan} from "../../src/agent_rocko/ui/creator-production-panel.js";
import {VMEClient} from "../../src/agent_rocko/ui/vme-client.js";

test("production preserves typed Speech controls, consent and selected capacity", () => {
  const value=creatorProductionPlan(()=>({shots:[]}),()=>" Film ",{model:"speecht5",mode:"dedicated",device:"cuda:1",precision:"fp32",
    values:{speed:"1.2",normalize:"false"},catalog:{models:{speecht5:{}},field_contracts:{speed:{type:"number"},normalize:{type:"boolean"}}},advanced:'{"consent":{"test":true}}'});
  assert.deepEqual(value.speech,{model:"speecht5",request:{speed:1.2,normalize:false},consent:{test:true}});
  assert.equal(value.project_name,"Film");assert.equal(value.setup.device,"cuda:1");assert.equal(value.render,true);
});

test("production client rejects cross-operation status and mismatched project review", async () => {
  const source={production_id:"one",project:{kind:"named",name:"Film"},state:"awaiting_review",active:false,stage:"review",receipts:{},review_token:"a".repeat(64),review:{project:{kind:"named",name:"Film"},revision:1,render_requested:true}};
  let result=source;const client=new VMEClient({invoke:async()=>result});
  assert.deepEqual(await client.productionAction({action:"status",production_id:"one"}),source);
  result={...source,production_id:"another"};await assert.rejects(client.productionAction({action:"status",production_id:"one"}),/invalid/);
  result={...source,review:{...source.review,project:{kind:"named",name:"Other"}}};await assert.rejects(client.productionAction({action:"status",production_id:"one"}),/invalid/);
});

test("narration loudness is explicit and leaves old production plans unchanged", () => {
  const plan = state => creatorProductionPlan(() => ({ shots: [] }), () => "Film", { model: "kokoro", ...state });
  const original = plan({});
  assert.equal(Object.hasOwn(original, "normalize_narration"), false);
  assert.deepEqual(plan({ normalizeNarration: false }), original);
  assert.deepEqual(plan({ normalizeNarration: true }), { ...original, normalize_narration: true });
});

test("production list supports bounded cursors and refuses malformed pages", async () => {
  const calls = []; let response = { productions: [], next_cursor: "production:page-one" };
  const client = new VMEClient({ invoke: async (path, options) => { calls.push(options.body); return response; } });
  assert.deepEqual(await client.productionAction({ action: "list", limit: 2 }), response);
  assert.deepEqual(await client.productionAction({ action: "list", after_document_id: response.next_cursor }), response);
  assert.equal(calls[1].after_document_id, "production:page-one");
  for (const limit of [0, 101, true, "10"]) await assert.rejects(client.productionAction({ action: "list", limit }));
  response = { productions: [], next_cursor: "../wrong cursor" };
  await assert.rejects(client.productionAction({ action: "list" }), /invalid/);
});
