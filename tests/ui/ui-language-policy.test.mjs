import assert from 'node:assert/strict';
import test from 'node:test';
import {jargonWords} from '../browser/ui_language_policy.mjs';
import {readdirSync,readFileSync} from 'node:fs';
test('plain-language guard flags engine vocabulary without matching ordinary words',()=>{
  assert.deepEqual(jargonWords('Reading exact operation truth. Waiting for the durable authority.'),['exact','truth','durable','authority']);
  assert.deepEqual(jargonWords('Member capsule IDs and workload receipts'),['capsule','workload','receipts']);
  assert.deepEqual(jargonWords('Release the model. Enter exactly 4 digits. Your tasks are saved.'),[]);
  assert.deepEqual(jargonWords('Capsules / CAPSULES'),['capsules']);
  assert.deepEqual(jargonWords('No validated optional-component page is retained.'),['validated','retained']);
});
test('reviewed misleading headers and button copy do not return to product views',()=>{
  const banned=['LIVE PRODUCT PROJECTION','READ-ONLY OPERATIONS CORE','CURRENT TRUTH','EDIT TRUTH','FINISH TRUTH',
    'NO-EFFECT LOAD PREFLIGHT','NO-EFFECT TEAM PREFLIGHT','EXACT RECORDED RELATIONSHIPS','OPTIONAL COMPONENT TRUTH',
    'Refresh placement truth','SELECTED ORCHESTRATOR'];
  const folder=new URL('../../src/agent_rocko/ui/',import.meta.url);
  for(const name of readdirSync(folder).filter(n=>n.endsWith('.js')&&!n.endsWith('-client.js'))){
    const source=readFileSync(new URL(name,folder),'utf8');
    for(const phrase of banned)assert.ok(!source.includes(JSON.stringify(phrase)),`${name}: ${phrase}`);
  }
});
