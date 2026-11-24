import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';

const source = readFileSync(new URL('../../src/agent_rocko/ui/app.js', import.meta.url), 'utf8');
function node(tag, className, textContent = '') {
  return {tag, className, textContent, children:[], dataset:{}, listeners:{},
    setAttribute(){}, append(...children){this.children.push(...children);},
    addEventListener(type, fn){this.listeners[type]=fn;}};
}
function descendants(root) { return [root,...root.children.flatMap(descendants)]; }

test('stopped request offers text-only draft with an uncertainty warning', () => {
  const start=source.indexOf('function conversationTurn('), end=source.indexOf('\n}',start);
  const calls=[];
  const context=vm.createContext({element:node, humanizeToken:x=>x, conversationMessage:(_role,text)=>node('p','',text),
    formatNanosecondTime:()=>'', renderChatArtifactActions:()=>null, navigate(){}});
  vm.runInContext(source.slice(start,end+2),context);
  const turn={requestId:'r1',status:'cancelled',user:{content:'Original request'},assistant:null,
    submittedAtNs:1,notification:null};
  const root=context.conversationTurn(turn,null,null,(...args)=>calls.push(args));
  const all=descendants(root), button=all.find(x=>x.textContent==='Copy message to draft');
  assert.ok(button); assert.ok(all.some(x=>String(x.textContent).includes('unknown outcome')));
  assert.ok(all.some(x=>String(x.textContent).includes('does not send or reuse an approval')));
  assert.ok(all.some(x=>String(x.textContent).includes('current execution settings')));
  button.listeners.click(); assert.deepEqual(calls,[['r1','Original request']]);
  const missing=descendants(context.conversationTurn({...turn,user:null},null,null,()=>{}));
  assert.equal(missing.some(x=>x.textContent==='Copy message to draft'),false);
  assert.ok(missing.some(x=>String(x.textContent).includes('not in this loaded history')));
  assert.equal(descendants(context.conversationTurn({...turn,status:'completed'},null,null,()=>{}))
    .some(x=>x.textContent==='Copy message to draft'),false);
});

test('draft copy preserves an existing draft and never sends or changes stale agents', () => {
  const start=source.indexOf('}, (requestId, prompt) => {');
  const end=source.indexOf('\n        }));',start);
  assert.ok(start>=0 && end>start);
  const fn=source.slice(start+3,end+10); // (requestId, prompt) => { ... }
  const calls=[], errors=[];
  const context=vm.createContext({isMounted:()=>true,uiState:{selectedCapsuleId:'rocko'},capsule:{capsuleId:'rocko'},
    latest:{turns:[{requestId:'r1',status:'cancelled',user:{content:'Original request'}}]},
    input:{value:'',focus(){calls.push('focus');}},error:{dataset:{}},showError:x=>errors.push(x),
    clearError:()=>{errors.length=0;},
    conversationClient:{setDraft:(_handle,text)=>calls.push(['draft',text])},handle:{},updateComposer:()=>calls.push('update')});
  vm.runInContext('copy = '+fn,context);
  context.copy('r1','Original request');
  assert.equal(context.input.value,'Original request');
  assert.deepEqual(calls,[['draft','Original request'],'update','focus']);
  context.input.value='My own draft'; context.copy('r1','Original request');
  assert.equal(context.input.value,'My own draft'); assert.match(errors[0],/draft is not empty/);
  assert.equal(calls.length,3);
  context.input.value=''; context.copy('r1','Original request');
  assert.equal(errors.length,0); assert.equal(context.input.value,'Original request');
  assert.equal(calls.length,6);
  context.input.value=''; context.uiState.selectedCapsuleId='other';context.copy('r1','Original request');
  assert.equal(context.input.value,''); assert.equal(calls.length,6);
  context.uiState.selectedCapsuleId='rocko';
  context.conversationClient.setDraft=()=>{throw new RangeError('draft rejected');};
  context.copy('r1','Original request');
  assert.equal(context.input.value,''); assert.match(errors[0],/Could not copy/);
  assert.equal(calls.length,6);
});
