import assert from 'node:assert/strict';
import test from 'node:test';
import {humanError,errorState,loadingState,emptyState} from '../../src/agent_rocko/ui/ui-states.js';

test('error presentation keeps typed diagnostics without inventing retry or refresh success',()=>{
  const original=Object.assign(new Error('principal is not authorized for this Canvas'),{status:403,code:'canvases.forbidden',requestId:'request-123'});
  const info=humanError(original);
  assert.match(info.message,/permission/);assert.doesNotMatch(info.message,/principal|authority/);
  assert.equal(info.detail,original.message);assert.equal(info.identity.request_id,'request-123');
  assert.equal(original.message,'principal is not authorized for this Canvas');
  for(const status of [409,429,503]) {
    const message=humanError({status}).message;
    assert.doesNotMatch(message,/was refreshed|has been refreshed|cancelled|did not run|retrying automatically/i);
  }
  assert.match(humanError({status:408}).message,/may still be running/);
  assert.match(humanError({status:408},{readOnly:true}).message,/Loading did not finish/);
});
test('specific inference outcomes retain different recovery directions',()=>{
  assert.match(humanError({code:'models.inference.request_identity_conflict',status:409}).message,/earlier work/);
  assert.match(humanError({code:'models.inference.output_budget_exhausted',status:422}).message,/Maximum output tokens/);
  assert.match(humanError({code:'models.inference.resource_not_admitted',status:429}).message,/resources/);
});
test('offline errors explain startup waits and trusted user guidance remains visible',()=>{
  const info=humanError(new TypeError('Failed to fetch'));
  assert.match(info.message,/still be starting/);assert.match(info.message,/before repeating/);
  assert.doesNotMatch(humanError(new TypeError('Failed to fetch'),{readOnly:true}).message,/repeating/);
  const expected='Batch stopped on an unconfirmed result. Check the saved job before trying again.';
  assert.equal(humanError(Object.assign(new Error('debug'),{userMessage:expected})).message,expected);
});
class Node {
  constructor(tag,css='',text=null){this.tagName=tag;this.className=css;this.textContent=text;this.children=[];this.attributes={};this.dataset={};this.listeners={};}
  append(...children){this.children.push(...children);}
  setAttribute(key,value){this.attributes[key]=value;}
  addEventListener(key,value){this.listeners[key]=value;}
}
const element=(...args)=>new Node(...args);
test('shared states expose busy and error roles and keep retry explicitly user initiated',()=>{
  let retries=0;
  const loading=loadingState('Loading voices…',{element});
  assert.equal(loading.attributes.role,'status');assert.equal(loading.attributes['aria-busy'],'true');
  const error=errorState(Object.assign(new Error('<script>bad response</script>'),{status:503}),{element,readOnly:false,onRetry:()=>retries++});
  assert.equal(error.attributes.role,'alert');assert.equal(retries,0);
  error.children.find(n=>n.tagName==='button').listeners.click();assert.equal(retries,1);
  const details=error.children.find(n=>n.tagName==='details');assert.ok(details);
  assert.match(details.children.find(n=>n.tagName==='pre').textContent,/<script>/);
  assert.equal(details.open,undefined,'technical details start closed');
  assert.equal(emptyState('No jobs yet','Start a task in Chat.',{element}).children[0].textContent,'No jobs yet');
});
