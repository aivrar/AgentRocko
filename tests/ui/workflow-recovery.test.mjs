import assert from 'node:assert/strict';
import test from 'node:test';
import { createWorkflowRecoveryControls } from '../../src/agent_rocko/ui/workflow-recovery-controls.js';
import { validateWorkflowRecovery } from '../../src/agent_rocko/ui/orchestrator-client.js';
import { GovernanceClient } from '../../src/agent_rocko/ui/governance-client.js';

class Element {
  constructor(tag){this.tagName=tag;this.children=[];this.attributes={};this.listeners={};this._text='';}
  set textContent(value){this._text=value;this.children=[];}
  get textContent(){return this._text+this.children.map(n=>n.textContent).join(' ');}
  setAttribute(key,value){this.attributes[key]=value;}
  append(...nodes){this.children.push(...nodes);}
  replaceChildren(...nodes){this.children=[...nodes];}
  addEventListener(key,value){this.listeners[key]=value;}
}
const all=root=>[root,...root.children.flatMap(all)];
const policy={retry_once:true,fallback_capsules:{work:['backup']},minimum_context_tokens:16384,privacy:'local_only'};

test('recovery controls start on with the defaults, retain ordered backups and send null when turned off',()=>{
  const previous=globalThis.document;globalThis.document={createElement:tag=>new Element(tag)};
  try{
    let workloads=[{workload_id:'work',capsule_id:'main',role:'worker'}];
    const args={getWorkloads:()=>workloads,getCapsules:()=>[{capsule_id:'backup',capsule_kind:'worker'}]};
    const panel=createWorkflowRecoveryControls(args), field=name=>all(panel.root).find(n=>n.attributes['aria-label']===name);
    assert.equal(panel.value(),undefined);  // On, with the service's defaults.
    assert.equal(field('Enable model recovery').checked,true);assert.equal(field('Recovery model access').value,'route');
    panel.load(policy);assert.deepEqual(panel.value(),policy);
    field('work backup 2').value='backup';field('work backup 2').listeners.change();
    assert.throws(()=>panel.value(),/backup agent order/);
    field('work backup 2').value='';field('work backup 2').listeners.change();
    field('Recovery minimum context (tokens)').value='bad';
    const draft=panel.exportDraft(), copy=createWorkflowRecoveryControls(args);copy.restore(draft);
    assert.deepEqual(copy.exportDraft(),draft);assert.throws(()=>copy.value());
    field('Recovery minimum context (tokens)').value='16384';
    workloads=[{workload_id:'new',capsule_id:'main',role:'worker'}];
    assert.throws(()=>panel.value(),/Assignments changed/);
    field('Enable model recovery').checked=false;assert.equal(panel.value(),null);
    panel.load(null);assert.equal(field('Enable model recovery').checked,false);assert.equal(panel.value(),null);
    panel.load(undefined);assert.equal(field('Enable model recovery').checked,true);
  }finally{globalThis.document=previous;}
});

test('only explicit bounded recovery policies reach the governance API',async()=>{
  const calls=[];const client=new GovernanceClient({invoke:async(path,options)=>{calls.push({path,options});return {};}});
  const request={action:'create_workflow',workflow_id:'flow',owner_capsule_id:'owner',command_id:'create',policy:{failure_recovery:policy},
    workloads:[{workload_id:'work',capsule_id:'worker',role:'worker',routing_phase:'operation.repository-analysis.worker',prompt:'Inspect',depends_on:[],max_output_tokens:512},
      {workload_id:'review',capsule_id:'reviewer',role:'reviewer',routing_phase:'operation.repository-analysis.reviewer',prompt:'Review',depends_on:['work'],max_output_tokens:512}]};
  await client.manageOrchestrator(request);assert.deepEqual(calls[0].options.body.policy.failure_recovery,policy);
  for(const changes of [{retry_once:'true'},{privacy:'automatic'},{minimum_context_tokens:0},
    {fallback_capsules:{work:['backup','backup']}},{fallback_capsules:{work:Array(5).fill('backup')}},{extra:true}]){
    assert.throws(()=>validateWorkflowRecovery({...policy,...changes}));
    await assert.rejects(client.manageOrchestrator({...request,policy:{failure_recovery:{...policy,...changes}}}));
  }
  assert.equal(calls.length,1);
  assert.equal(validateWorkflowRecovery(null),null);
  assert.deepEqual(validateWorkflowRecovery({...policy,privacy:'route'}),{...policy,privacy:'route'});
  await client.manageOrchestrator({...request,policy:{failure_recovery:null}});
  assert.equal(calls[1].options.body.policy.failure_recovery,null);
});
