import test from 'node:test';
import assert from 'node:assert/strict';
import {agentPickerRows,rememberAgentVisit,readAgentVisits} from '../../src/agent_rocko/ui/agent-picker.js';
test('agent picker keeps Rocko, selection and attention reachable without dumping the old directory',()=>{
  const items=Array.from({length:30},(_,i)=>({capsule_id:`agent-${i}`,updated_at_ns:String(i+1),state:'active'}));
  items[3].state='waiting';
  const rows=agentPickerRows(items,{masterId:'agent-0',selectedId:'agent-1',visits:[['agent-2',100]]});
  assert.deepEqual(rows[0].items.map(r=>r.capsule_id),['agent-0','agent-1']);
  assert.equal(rows[1].items[0].capsule_id,'agent-3');
  assert.equal(rows[2].items.length,8);assert.equal(rows[2].items[0].capsule_id,'agent-2');
  const flat=agentPickerRows(items,{showAll:true}).flatMap(r=>r.items);
  assert.equal(flat.length,30);assert.equal(items.length,30);
});
test('old and acknowledged failures do not swamp waiting agents; recency combines views and updates',()=>{
  const now=1700000000000,ns=ms=>String(BigInt(ms)*1000000n);
  const old=Array.from({length:50},(_,i)=>({capsule_id:`old-${i}`,state:'failed',updated_at_ns:ns(now-10*86400000)}));
  const items=[...old,{capsule_id:'waiting',state:'waiting',updated_at_ns:ns(now-1000)},
    {capsule_id:'new-failure',state:'failed',updated_at_ns:ns(now-1000)},
    {capsule_id:'seen-failure',state:'failed',updated_at_ns:ns(now-2000)},
    {capsule_id:'new-update',state:'active',updated_at_ns:ns(now)}];
  const rows=agentPickerRows(items,{now,visits:[['seen-failure',now-500],['old-1',now-86400000]]});
  assert.deepEqual(rows[0].items.map(r=>r.capsule_id).sort(),['new-failure','waiting']);
  assert.equal(rows[1].items[0].capsule_id,'new-update');
  assert.equal(agentPickerRows(items,{now,showAll:true}).flatMap(r=>r.items).length,54);
});
test('agent search matches names and IDs and still retains current selection',()=>{
  const rows=agentPickerRows([{capsule_id:'one',name:'Writer'},{capsule_id:'two',name:'Reviewer'},{capsule_id:'three'}],{selectedId:'three',query:'writer',label:r=>r.name||r.capsule_id});
  assert.deepEqual(rows.flatMap(r=>r.items).map(r=>r.capsule_id),['three','one']);
});

test('archived agents stay out of recent choices but remain searchable and available in Show all',()=>{
  const items=[{capsule_id:'old',name:'Archived work',status:'archived',updated_at_ns:'100'},
    {capsule_id:'current',name:'Current work',status:'active',updated_at_ns:'1'}];
  assert.deepEqual(agentPickerRows(items).flatMap(g=>g.items).map(r=>r.capsule_id),['current']);
  assert.equal(agentPickerRows(items,{showAll:true}).flatMap(g=>g.items).length,2);
  assert.equal(agentPickerRows(items,{query:'old'}).flatMap(g=>g.items)[0].capsule_id,'old');
});
test('recent preferences store only bounded IDs and times, tolerate disabled or corrupt storage',()=>{
  let data='invalid';const storage={getItem:()=>data,setItem:(key,value)=>{data=value;}};
  assert.deepEqual(readAgentVisits(storage),[]);
  for(let i=0;i<80;i++)rememberAgentVisit(`agent-${i}`,storage,i);
  assert.equal(readAgentVisits(storage).length,64);
  rememberAgentVisit('agent-79',storage,100);assert.equal(readAgentVisits(storage).filter(r=>r[0]==='agent-79').length,1);
  assert.doesNotThrow(()=>rememberAgentVisit('one',{getItem(){throw Error('disabled');},setItem(){throw Error('disabled');}}));
});
