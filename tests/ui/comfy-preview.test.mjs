import assert from 'node:assert/strict';
import test from 'node:test';
import {ComfyClient, ComfyClientError} from '../../src/agent_rocko/ui/comfy-client.js';

test('sampling preview validates exact run, bounds and cancellation without mutation payloads', async () => {
  const good = {operation_id:'preview-one',generation:'generation-one',state:'active',reason:'no_frame',node_id:'3',progress_fraction:0.5,image:null};
  let response = good; const calls = [], controller = new AbortController();
  const client = new ComfyClient({invoke:async(path, options)=>{calls.push({path,...options});return response;}});
  assert.equal((await client.preview('preview-one',{generation:'generation-one',signal:controller.signal})).progress_fraction,0.5);
  assert.deepEqual(calls[0].body,{action:'preview',operation_id:'preview-one',generation:'generation-one'});
  assert.equal(calls[0].signal,controller.signal);
  assert.equal(calls[0].timeoutMs,7000);
  for (const patch of [{operation_id:'other'}, {generation:'other'}, {progress_fraction:NaN}, {reason:'frame'},
    {reason:'frame',image:{media_type:'image/png',base64:'YWJj',sha256:'a'.repeat(64),width:2048,height:2048}}]) {
    response={...good,...patch};
    await assert.rejects(client.preview('preview-one',{generation:'generation-one'}),ComfyClientError);
  }
});
