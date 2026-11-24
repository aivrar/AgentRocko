import assert from "node:assert/strict";
import test from "node:test";
import {activeAudioEdits} from "../../src/agent_rocko/ui/finish-workspace.js";
test("effect bypass is reversible, preserves order/settings, and never leaks UI fields",()=>{
 const edits=[{type:"gain",params:{gain_db:2}},{type:"reverb",params:{room_size:0.7},enabled:false},{type:"normalize",params:{target_db:-1},enabled:true}];
 const active=activeAudioEdits(edits);assert.deepEqual(active.map(e=>e.type),["gain","normalize"]);
 assert.ok(active.every(e=>Object.keys(e).sort().join()==="params,type"));
 active[0].params.gain_db=8;assert.equal(edits[0].params.gain_db,2);
 edits[1].enabled=true;assert.deepEqual(activeAudioEdits(edits)[1],{type:"reverb",params:{room_size:0.7}});
 edits.forEach(e=>e.enabled=false);assert.deepEqual(activeAudioEdits(edits),[]);
});
