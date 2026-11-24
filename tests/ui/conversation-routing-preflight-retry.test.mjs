import assert from "node:assert/strict";
import test from "node:test";
import {createConversationRoutingPreflight} from "../../src/agent_rocko/ui/conversation-routing-preflight.js";

// Source261: a failed check retries by itself (10 s, doubling, at most 60 s) until one succeeds; a good one polls nothing.
const good = {session_id:"session-owner",status:"current",rebind_required:false,snapshot_only:true};
function fixture(answers) {
  const timers=[],states=[]; let mounted=true, calls=0;
  const api=createConversationRoutingPreflight({capsuleId:"owner",sessionId:"session-owner",
    invoke:async()=>{const answer=answers[Math.min(calls++,answers.length-1)]; if(answer instanceof Error)throw answer; return answer;},
    onState:value=>states.push(value),isMounted:()=>mounted,
    later:(run,ms)=>{const timer={run,ms,cancelled:false};timers.push(timer);return()=>{timer.cancelled=true;};}});
  return {api,timers,states,calls:()=>calls,setMounted:value=>{mounted=value;}};
}
const fire=async timer=>{timer.run(); await new Promise(done=>setImmediate(done));};

test("a timed-out check clears by itself once the server answers",async()=>{
  const f=fixture([new Error("timeout"),new Error("timeout"),good]);
  await f.api.check();
  assert.match(f.api.state().message,/Could not check/);
  assert.deepEqual(f.timers.map(t=>t.ms),[10000]);
  await fire(f.timers[0]);
  assert.deepEqual(f.timers.map(t=>t.ms),[10000,20000]);
  await fire(f.timers[1]);
  assert.equal(f.api.state().message,""); assert.equal(f.calls(),3);
  assert.equal(f.timers.length,2);  // Succeeded: nothing more is scheduled.
  f.api.dispose();
});

test("the wait doubles to at most a minute, and a good answer resets it",async()=>{
  const f=fixture([new Error("x"),new Error("x"),new Error("x"),new Error("x"),new Error("x"),good,new Error("x")]);
  await f.api.check();
  for(let i=0;i<5;i++) await fire(f.timers[i]);
  assert.deepEqual(f.timers.map(t=>t.ms),[10000,20000,40000,60000,60000]);
  await f.api.check();
  assert.deepEqual(f.timers.at(-1).ms,10000);
  f.api.dispose();
});

test("a manual check, suspend, dispose or unmount stops the pending retry",async()=>{
  for(const action of ["check","suspend","dispose","unmount"]) {
    const f=fixture([new Error("x"),good]);
    await f.api.check();
    const pending=f.timers[0];
    if(action==="unmount"){f.setMounted(false);await fire(pending);assert.equal(f.calls(),1);}
    else{await f.api[action](); if(action!=="check") assert.equal(pending.cancelled,true);}
    if(action==="check") assert.equal(pending.cancelled,true);
    f.api.dispose();
  }
});

test("an answer for another conversation also retries, and still claims nothing",async()=>{
  const f=fixture([{...good,session_id:"foreign"},good]);
  await f.api.check();
  assert.match(f.api.state().message,/Could not check/); assert.equal(f.api.state().requiresUpdate,false);
  await fire(f.timers[0]);
  assert.equal(f.api.state().message,"");
  f.api.dispose();
});
