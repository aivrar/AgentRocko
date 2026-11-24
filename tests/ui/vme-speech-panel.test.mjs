import assert from "node:assert/strict";
import test from "node:test";
import { timelineSpeechOptions } from "../../src/agent_rocko/ui/vme-speech-panel.js";
import { VMEClient } from "../../src/agent_rocko/ui/vme-client.js";

test("timeline Speech selects only text and preserves typed optional overrides", () => {
  const loaded = {project:{speech:{model:"speecht5"},timeline:{clips:[{id:"text",type:"text"},{id:"video",type:"video"}]}}};
  const catalog = {models:{speecht5:{}},field_contracts:{speed:{type:"number"},voice:{type:"string"},normalize:{type:"boolean"}}};
  const value = timelineSpeechOptions(loaded, new Set(["text","video"]), {catalog,values:{speed:"1.25",voice:"",normalize:"false"},
    advanced:'{"request":{"seed":42}}',scope:"selected",captions:true,replaceSource:true,audioTrack:"1"});
  assert.deepEqual(value.clip_ids,["text"]);
  assert.deepEqual(value.speech,{request:{seed:42,speed:1.25,normalize:false}});
  assert.equal(value.placement.audio_track,1);
  assert.equal(value.placement.captions,true);
  assert.equal(value.timeout_seconds,1800);
});

test("Speech client rejects mismatched identity, counts and cross-project preview", async () => {
  const source={schema_version:1,batch_id:"batch",project:{kind:"current"},state:"paused",active:false,completed_items:0,
    items:[{clip_id:"text",state:"running",attempt:1,result:null,failure:null}],failure:null,placement_receipt:null};
  let result=source;
  const client=new VMEClient({invoke:async()=>result});
  assert.deepEqual(await client.speechAction({action:"status",batch_id:"batch"}),source);
  result={...source,batch_id:"other"};await assert.rejects(client.speechAction({action:"status",batch_id:"batch"}),/invalid/);
  result={...source,completed_items:1};await assert.rejects(client.speechAction({action:"status",batch_id:"batch"}),/invalid/);
  result={project:{kind:"named",name:"Other"},plan:{items:[{}],provider_calls:false}};
  await assert.rejects(client.speechAction({action:"preview",project:{kind:"current"},expected_change_token:"current:sha256:"+"a".repeat(24),options:{}}),/invalid/);
});
