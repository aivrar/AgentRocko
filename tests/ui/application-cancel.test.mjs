import assert from 'node:assert/strict';
import test from 'node:test';
import http from 'node:http';
import { FirstPartyApplicationClient } from '../../src/agent_rocko/ui/application-client.js';

const sid = `ui-${'a'.repeat(32)}`;
const csrf = 'b'.repeat(43);
const session = {schema_version:1,session_id:sid,csrf_token:csrf,api_prefix:'/api/ui/v1',expires_at_ms:9e12,idle_timeout_seconds:900};
const json = (body, status=200) => new Response(JSON.stringify(body), {status, headers:{'Content-Type':'application/json','Content-Length':String(Buffer.byteLength(JSON.stringify(body)))}});
const tick = () => new Promise(resolve => setImmediate(resolve));
async function until(check) {
  const deadline = Date.now()+2000;
  while (!check()) { assert.ok(Date.now()<deadline,'fixture deadline'); await tick(); }
}

test('real bounded HTTP pool: five ordinary transports leave cancellation reachable and keep siblings', async () => {
  const pending = new Map();
  const requests = [];
  let active=0, peak=0;
  function send(res, body) { const raw=JSON.stringify(body); res.writeHead(200,{'Content-Type':'application/json','Content-Length':Buffer.byteLength(raw)});res.end(raw); }
  const server = http.createServer((req,res) => {
    active++;peak=Math.max(peak,active);res.on('close',()=>active--);
    if (req.url==='/api/ui/session') return send(res,session);
    const id=req.headers['x-agent-rocko-request-id'];
    requests.push({path:req.url,id});
    if (req.url.endsWith('/cancel')) {
      assert.equal(req.headers['x-agent-rocko-csrf'],csrf);
      let data='';req.on('data',chunk=>data+=chunk);req.on('end',()=>{
        const target=JSON.parse(data).request_id;
        const original=pending.get(target);
        if (original) {pending.delete(target);send(original,{ok:true,result:{cancelled:true}});}
        send(res,{ok:true,result:{request_id:target,state:original?'signalled':'not_active'}});
      });
    } else { pending.set(id,res); }
  });
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
  const agent=new http.Agent({maxSockets:6});
  const fetchImpl=(path,init)=>new Promise((resolve,reject)=>{
    const req=http.request({host:'127.0.0.1',port:server.address().port,path,method:init.method,headers:init.headers,agent},res=>{
      const chunks=[];res.on('data',chunk=>chunks.push(chunk));res.on('end',()=>resolve(new Response(Buffer.concat(chunks),{status:res.statusCode,headers:res.headers})));
    });
    const abort=()=>req.destroy(new DOMException('aborted','AbortError'));
    init.signal.addEventListener('abort',abort,{once:true});
    req.on('close',()=>init.signal.removeEventListener('abort',abort));
    req.on('error',reject);req.end(init.body);if(init.signal.aborted)abort();
  });
  const clients=[new FirstPartyApplicationClient({fetchImpl}),new FirstPartyApplicationClient({fetchImpl})];
  const refs=[];const promises=[];
  try {
    await Promise.all(clients.map(client=>client._ensureSession()));
    for(let i=0;i<6;i++) promises.push(clients[i%2].invoke('/wait',{method:'POST',body:{i},onRequest:ref=>refs[i]=ref,timeoutMs:5000}));
    await until(()=>pending.size===5);
    assert.equal(refs.filter(Boolean).length,5,'queued operation has not dispatched');
    const ack=await clients[0].cancelRequest(refs[0]);
    assert.equal(ack.state,'signalled');
    assert.deepEqual(await promises[0],{cancelled:true});
    await until(()=>refs[5] && pending.size===5);
    assert.equal(pending.size,5,'only the target ended; queued sibling started');
    assert.ok(peak<=6);
    assert.equal(requests.filter(row=>row.path.endsWith('/cancel')).length,1);
    for(const res of pending.values())send(res,{ok:true,result:{cancelled:false}});
    pending.clear();
    const values=await Promise.all(promises);
    assert.equal(values.filter(v=>v.cancelled).length,1);
  } finally {
    for(const client of clients)client.dispose();
    await Promise.allSettled(promises);agent.destroy();
    await new Promise(resolve=>server.close(resolve));
  }
});

test('queued cancellation and dispatch callback failure never send a mutation; every slot releases', async () => {
  const held=[];const sent=[];
  const client=new FirstPartyApplicationClient({fetchImpl:async(path,init)=>{
    if(path==='/api/ui/session')return json(session);
    sent.push(path);
    return new Promise((resolve,reject)=>{held.push(resolve);init.signal.addEventListener('abort',()=>reject(new DOMException('aborted','AbortError')),{once:true});});
  }});
  const promises=[];
  try {
    await client._ensureSession();
    for(let i=0;i<5;i++)promises.push(client.invoke('/held',{method:'POST'}));
    await until(()=>sent.length===5);
    const controller=new AbortController();let exposed=false;
    const waiting=client.invoke('/never',{method:'POST',signal:controller.signal,onRequest:()=>exposed=true});
    await tick();controller.abort();await assert.rejects(waiting);
    assert.equal(exposed,false);assert.equal(sent.length,5);
    held.splice(0).forEach(resolve=>resolve(json({ok:true,result:{}})));await Promise.all(promises);
    await assert.rejects(client.invoke('/callback-refused',{method:'POST',onRequest:()=>{throw new Error('not dispatched');}}),/not dispatched/);
    assert.equal(sent.length,5);
    assert.equal(client._activeControllers.size,0);
  } finally {client.dispose();await Promise.allSettled(promises);}
});

test('cancel uses original session, a separate signal, strict ack and bounded duplicate control', async () => {
  let release;let calls=0;
  const client=new FirstPartyApplicationClient({fetchImpl:async(path,init)=>{
    if(path==='/api/ui/session')return json(session);
    calls++;
    return new Promise(resolve=>{release=()=>resolve(json({ok:true,result:{request_id:'target',state:'signalled'}}));});
  }});
  try {
    await client._ensureSession();
    await assert.rejects(client.cancelRequest({requestId:'target',sessionId:'wrong'}),error=>error.code==='ui.cancel_session_changed');
    const first=client.cancelRequest({requestId:'target',sessionId:sid});await until(()=>release);
    await assert.rejects(client.cancelRequest({requestId:'target',sessionId:sid}),error=>error.code==='ui.client_concurrency_limit');
    assert.equal(calls,1);release();assert.equal((await first).state,'signalled');
    assert.equal(client._controlControllers.size,0);
    client._fetch=async()=>json({ok:true,result:{request_id:'different',state:'signalled'}});
    await assert.rejects(client.cancelRequest({requestId:'target',sessionId:sid}),error=>error.code==='ui.cancel_response_invalid');
  } finally {client.dispose();}
});


for (const reason of ["abort", "dispose", "timer"]) test(`resolved transport handoff checks ${reason} before exposing request identity`, async () => {
  let timeout; let sent = 0; let exposed = 0;
  const client = new FirstPartyApplicationClient({
    fetchImpl: async () => { sent++; return json({}); },
    setTimeoutImpl: callback => { timeout = callback; return 1; }, clearTimeoutImpl: () => {}
  });
  const abort = new AbortController();
  // A free lane resolves synchronously, but the awaited continuation has not run yet.
  const work = client._fetchResponse('/prepared', {}, 5000, abort.signal, async response => response,
    {onDispatch: () => exposed++});
  if (reason === "abort") abort.abort();
  else if (reason === "dispose") client.dispose();
  else timeout();
  await assert.rejects(work);
  assert.equal(sent, 0); assert.equal(exposed, 0); assert.equal(client._activeControllers.size, 0);
  client.dispose();
});

for (const kind of ["invoke", "stream"]) for (const elapsed of [4000, 5001])
  test(`${kind} derives dispatch timeout after ${elapsed} ms of queued time`, async () => {
    const original = globalThis.performance; let now = 0; const held = []; const outgoing = [];
    globalThis.performance = { now: () => now };
    const client = new FirstPartyApplicationClient({ fetchImpl: async (path, init) => {
      if (path === '/api/ui/session') return json(session);
      if (path === '/hold') return new Promise(resolve => held.push(resolve));
      outgoing.push(init); throw new Error('outbound observed');
    }, setTimeoutImpl: () => 1, clearTimeoutImpl: () => {} });
    const work = [];
    try {
      await client._ensureSession();
      for (let i=0; i<5; i++) work.push(client._fetchResponse('/hold', {}, 10000, null, async r => r));
      await until(() => held.length === 5);
      const queued = client[kind]('/queued', { method: 'POST', timeoutMs: 5000 }).catch(error => error);
      await tick(); now = elapsed;
      held.shift()(json({})); await tick();
      const result = await queued;
      if (elapsed < 5000) {
        assert.match(result.message, /outbound observed/);
        assert.equal(outgoing.length, 1);
        assert.equal(Number(outgoing[0].headers['X-Agent-Rocko-Timeout-Ms']), 1000);
      } else { assert.equal(result.code, 'ui.request_timeout'); assert.equal(outgoing.length, 0); }
      held.splice(0).forEach(resolve => resolve(json({}))); await Promise.all(work);
      assert.equal(client._activeControllers.size, 0);
    } finally {
      held.splice(0).forEach(resolve => resolve(json({}))); client.dispose();
      await Promise.allSettled(work); globalThis.performance = original;
    }
  });
