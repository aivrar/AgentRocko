import assert from "node:assert/strict";
import test from "node:test";
import {createConversationRoutingPreflight} from "../../src/agent_rocko/ui/conversation-routing-preflight.js";

const snapshot = changes => ({session_id:"session-owner",status:"current",rebind_required:false,snapshot_only:true,...changes});
const deferred = () => { let resolve; const promise=new Promise(done=>{resolve=done;}); return {promise,resolve}; };
function fixture(invoke=async()=>snapshot()) {
  const calls=[],states=[]; let mounted=true;
  const api=createConversationRoutingPreflight({capsuleId:"owner",sessionId:"session-owner",
    invoke:async(...args)=>{calls.push(args);return invoke(...args);},
    onState:value=>states.push(value),isMounted:()=>mounted});
  return {api,calls,states,setMounted:value=>{mounted=value;}};
}

test("one current or uninitialized snapshot is read-only, with no poll or mutation",async()=>{
  for (const status of ["current","uninitialized"]) {
    const f=fixture(async()=>snapshot({status})); await f.api.check();
    assert.equal(f.calls.length,1);
    assert.equal(f.calls[0][0],"/orchestrators?action=routing&capsule_id=owner");
    assert.equal(f.calls[0][1].method,"GET"); assert.equal(f.calls[0][1].timeoutMs,5000);
    assert.deepEqual(f.api.state(),{pending:false,requiresUpdate:false,message:""});
    assert.ok(Object.isFrozen(f.api.state())); f.api.dispose();
  }
});

test("stale routing warns and directs to existing manual Manage recovery without a send lock",async()=>{
  const f=fixture(async()=>snapshot({status:"rebind_ready",rebind_required:true}));
  await f.api.check();
  assert.equal(f.api.state().requiresUpdate,true); assert.equal(f.api.state().pending,false);
  assert.equal('blocked' in f.api.state(),false);
  assert.match(f.api.state().message,/Manage/); assert.match(f.api.state().message,/draft and options are preserved/);
  assert.equal(f.calls.length,1); f.api.dispose();
});

test("pending checks keep the previous message without a flashing notice",async()=>{
  const held=deferred(),f=fixture(()=>held.promise);
  const pending=f.api.check();
  assert.equal(f.api.state().pending,true); assert.equal(f.api.state().message,"");
  held.resolve(snapshot()); await pending; f.api.dispose();
  const again=deferred(); let count=0;
  const g=fixture(()=>++count===1?Promise.resolve(snapshot({status:"rebind_ready",rebind_required:true})):again.promise);
  await g.api.check(); const warning=g.api.state().message;
  const refresh=g.api.check(); assert.equal(g.api.state().message,warning);
  again.resolve(snapshot()); await refresh; assert.equal(g.api.state().message,"");g.api.dispose();
});

test("blocked routing gives distinct unfinished-work or system-change guidance",async()=>{
  const f=fixture(async()=>snapshot({status:"blocked",rebind_required:true})); await f.api.check();
  assert.match(f.api.state().message,/work is unfinished or after a system change/);
  assert.match(f.api.state().message,/Manage/); assert.equal('blocked' in f.api.state(),false); f.api.dispose();
});

test("a system mismatch is not described as current or fixable by routing rebind",async()=>{
  const f=fixture(async()=>snapshot({status:"blocked",rebind_required:false,system_policy_match:false}));
  await f.api.check();
  assert.equal(f.api.state().requiresUpdate,false);
  assert.equal(f.api.state().reviewAvailable,true);
  assert.match(f.api.state().message,/older system instructions/);
  assert.match(f.api.state().message,/Copy your draft/);
  assert.match(f.api.state().message,/New agent/);
  assert.match(f.api.state().message,/history stays saved/);
  f.api.dispose();
});

test("missing access, unavailable or foreign snapshots show an unconfirmed check without claiming a stale policy",async()=>{
  for (const response of [null,snapshot({session_id:"foreign"}),snapshot({status:"blocked"})]) {
    const f=fixture(async()=>response); await f.api.check();
    assert.match(f.api.state().message,/Could not check/);
    assert.equal(f.api.state().requiresUpdate,false);
    assert.equal(f.api.state().reviewAvailable,true);
    assert.equal(f.api.state().pending,false); f.api.dispose();
  }
  const f=fixture(async()=>{throw new Error("403 private details");}); await f.api.check();
  assert.equal(f.api.state().requiresUpdate,false); assert.match(f.api.state().message,/Could not check/);
  assert.doesNotMatch(f.api.state().message,/403 private details/);
  f.api.dispose();
});

test("an unavailable refresh cannot claim the session is stale or lock out a valid external rebind",async()=>{
  let fail=false;
  const f=fixture(async()=>{if(fail)throw new Error("offline");return snapshot({status:"blocked",rebind_required:true});});
  await f.api.check(); fail=true; await f.api.check();
  assert.equal(f.api.state().requiresUpdate,false); assert.match(f.api.state().message,/Could not check/);
  f.api.dispose();
});

test("older, suspended and disposed replies cannot overwrite the current conversation",async()=>{
  const older=deferred(); let count=0;
  const f=fixture(()=>++count===1?older.promise:Promise.resolve(snapshot()));
  const first=f.api.check(); await f.api.check();
  older.resolve(snapshot({status:"blocked",rebind_required:true})); await first;
  assert.equal(f.api.state().requiresUpdate,false); assert.equal(f.calls[0][1].signal.aborted,true);
  f.api.dispose();
  for(const action of ["suspend","dispose","unmount"]) {
    const held=deferred(),g=fixture(()=>held.promise); const pending=g.api.check();
    const before=g.states.length;
    if(action==="unmount")g.setMounted(false);else g.api[action]();
    held.resolve(snapshot({status:"blocked",rebind_required:true})); await pending;
    assert.equal(g.states.length,before); g.api.dispose();
  }
});
