import test from 'node:test';
import assert from 'node:assert/strict';
import {createMediaPicker,mediaChoiceName} from '../../src/agent_rocko/ui/media-picker.js';

class Node {
  constructor(tag){this.tagName=tag;this.children=[];this.listeners={};this.attrs={};this.dataset={};this.open=false;this.value='';this._text='';}
  set textContent(value){this._text=value??'';this.children=[];}
  get textContent(){return this._text+this.children.map(n=>typeof n==='string'?n:n.textContent).join('');}
  append(...nodes){this.children.push(...nodes);}
  replaceChildren(...nodes){this.children=nodes;this._text='';}
  setAttribute(name,value){this.attrs[name]=value;}
  addEventListener(name,fn){(this.listeners[name]??=[]).push(fn);}
  emit(name,event={}){for(const fn of this.listeners[name]||[])fn(event);}
  querySelector(tag){return this.children.find(n=>n.tagName===tag)||this.children.map(n=>n.querySelector?.(tag)).find(Boolean);}
  focus(){this.focused=true;}
}
const documentRef={createElement:tag=>new Node(tag)};
const tick=()=>new Promise(resolve=>setImmediate(resolve));
const artifact=(id,type='audio/wav')=>({artifact_id:id,media_type:type,created_at_ns:1792800000000000000});
const page=(items,more=false)=>({artifacts:items,names:Object.fromEntries(items.map((a,i)=>[a.artifact_id,`Clip ${i+1}`])),hasMore:more,nextAfterArtifactId:more?'cursor':null,artifactInventoryRevision:9,curationRevision:4});
function descendants(root){return [root,...root.children.flatMap(n=>typeof n==='object'?descendants(n):[])];}
const byText=(root,text)=>descendants(root).find(n=>n.tagName==='button'&&n.textContent===text);

test('Media chooser reads only when opened and carries family, search and stable page revisions',async()=>{
  const calls=[],chosen=[];
  const picker=createMediaPicker({documentRef,family:'audio',label:'Source audio',onSelect:(a,n)=>chosen.push([a,n]),
    artifactClient:{async readMediaPage(args){calls.push(args);return calls.length===1?page([artifact('a')],true):page([artifact('b')]);}}});
  assert.equal(calls.length,0);
  const details=picker.element.querySelector('details');details.open=true;details.emit('toggle');await tick();
  assert.equal(calls.length,1);assert.equal(calls[0].family,'audio');assert.equal(calls[0].sort,'newest');assert.equal(calls[0].limit,12);
  byText(picker.element,'Next items').emit('click');await tick();
  assert.equal(calls[1].afterArtifactId,'cursor');assert.equal(calls[1].expectedArtifactInventoryRevision,9);assert.equal(calls[1].expectedCurationRevision,4);
  byText(picker.element,'Clip 1').emit('click');
  assert.equal(chosen[0][0].artifact_id,'b');assert.equal(chosen[0][1],'Clip 1');assert.equal(details.open,false);
  assert.equal(details.querySelector('summary').focused,true);assert.equal(calls.length,2,'selection does not download/import/run');
  details.open=true;details.emit('toggle');const input=details.querySelector('input');input.value='night';
  let prevented=false;input.emit('keydown',{key:'Enter',preventDefault(){prevented=true;}});await tick();
  assert.equal(prevented,true);assert.equal(calls[2].query,'night');assert.equal(calls[2].afterArtifactId,null);
  picker.dispose();
});

test('closed/disposed chooser aborts reads and cannot accept late results or selections',async()=>{
  let resolve,signal,selected=0;
  const picker=createMediaPicker({documentRef,onSelect(){selected++;},artifactClient:{readMediaPage(args){signal=args.signal;return new Promise(r=>resolve=r);}}});
  const details=picker.element.querySelector('details');details.open=true;details.emit('toggle');
  details.open=false;details.emit('toggle');assert.equal(signal.aborted,true);
  resolve(page([artifact('late')]));await tick();assert.equal(byText(picker.element,'Clip 1'),undefined);assert.equal(selected,0);
  picker.dispose();details.open=true;details.emit('toggle');assert.equal(selected,0);
});

test('failed Media read offers explicit retry; disabled picker performs no reads',async()=>{
  let calls=0;
  const picker=createMediaPicker({documentRef,onSelect(){},artifactClient:{async readMediaPage(){calls++;if(calls===1)throw new TypeError('Failed to fetch');return page([]);}}});
  const details=picker.element.querySelector('details');details.open=true;details.emit('toggle');await tick();
  assert.match(picker.element.textContent,/Cannot reach Rocko/);assert.equal(calls,1);
  byText(picker.element,'Try again').emit('click');await tick();assert.equal(calls,2);assert.match(picker.element.textContent,/No matching items/);
  picker.dispose();
  const disabled=createMediaPicker({documentRef,disabled:true,onSelect(){},artifactClient:{readMediaPage(){throw Error('must not read');}}});
  const panel=disabled.element.querySelector('details');panel.open=true;panel.emit('toggle');assert.equal(panel.querySelector('input').disabled,true);disabled.dispose();
});

test('friendly Media names prefer saved names and never fall back to the raw digest',()=>{
  const a=artifact('sha256:'+'a'.repeat(64));
  assert.equal(mediaChoiceName(a,{[a.artifact_id]:'Ocean sound'}),'Ocean sound');
  assert.match(mediaChoiceName(a),/^Audio · /);assert.ok(!mediaChoiceName(a).includes('sha256:'));
  assert.match(mediaChoiceName(a,{[a.artifact_id]:a.artifact_id}),/^Audio · /);
  assert.equal(mediaChoiceName({...a,metadata:{filename:'Interview.wav'}},{[a.artifact_id]:a.artifact_id}),'Interview.wav');
});

test('close during the next page reloads on reopen instead of retaining a spinner',async()=>{
  let calls=0,release,signal;
  const picker=createMediaPicker({documentRef,onSelect(){},artifactClient:{readMediaPage(args){
    calls++;if(calls===2){signal=args.signal;return new Promise(r=>release=r);}return Promise.resolve(page([artifact('a')],true));
  }}});
  const details=picker.element.querySelector('details');details.open=true;details.emit('toggle');await tick();
  byText(picker.element,'Next items').emit('click');assert.equal(calls,2);
  details.open=false;details.emit('toggle');assert.equal(signal.aborted,true);
  details.open=true;details.emit('toggle');await tick();assert.equal(calls,3);assert.ok(byText(picker.element,'Clip 1'));
  release(page([artifact('old')]));await tick();assert.equal(calls,3);picker.dispose();
});

test('changing query disables old cursor; Newest clears it, and redraw keeps open/search intent',async()=>{
  const state={},calls=[];
  const client={async readMediaPage(args){calls.push(args);return page([artifact('a')],true);}};
  const picker=createMediaPicker({documentRef,viewState:state,artifactClient:client,onSelect(){}});
  const details=picker.element.querySelector('details');details.open=true;details.emit('toggle');await tick();
  const query=details.querySelector('input');query.value='moon';query.emit('input');
  assert.equal(byText(picker.element,'Next items').disabled,true);
  byText(picker.element,'Search').emit('click');await tick();assert.equal(calls.at(-1).query,'moon');
  picker.dispose();
  const restored=createMediaPicker({documentRef,viewState:state,artifactClient:client,onSelect(){}});await tick();
  assert.equal(restored.element.querySelector('details').open,true);assert.equal(restored.element.querySelector('input').value,'moon');
  byText(restored.element,'Newest items').emit('click');await tick();assert.equal(calls.at(-1).query,'');assert.equal(restored.element.querySelector('input').value,'');restored.dispose();
});

test('mixed finishing pages exclude reports and images without failing on missing media types',async()=>{
  const picker=createMediaPicker({documentRef,allowedFamilies:['audio','video'],onSelect(){},artifactClient:{async readMediaPage(){
    return page([artifact('a',null),artifact('b','image/png'),artifact('c','audio/wav'),artifact('d','video/mp4')]);
  }}});
  const details=picker.element.querySelector('details');details.open=true;details.emit('toggle');await tick();
  assert.equal(byText(picker.element,'Clip 1'),undefined);assert.equal(byText(picker.element,'Clip 2'),undefined);
  assert.ok(byText(picker.element,'Clip 3'));assert.ok(byText(picker.element,'Clip 4'));picker.dispose();
});

test('items the page left out are reported in the chooser, not swallowed',async()=>{
  const skipped=[{index:1,reason:'media_type is invalid'},{index:2,reason:'media_type is invalid'}];
  let reply=()=>({...page([artifact('a')]),skipped});
  const picker=createMediaPicker({documentRef,onSelect(){},artifactClient:{async readMediaPage(){return reply();}}});
  const details=picker.element.querySelector('details');details.open=true;details.emit('toggle');await tick();
  assert.ok(byText(picker.element,'Clip 1'),'the good item is still offered');
  assert.match(picker.element.textContent,/2 items could not be shown: media_type is invalid\./);
  const note=descendants(picker.element).find(n=>n.tagName==='p'&&/could not be shown/.test(n.textContent));
  assert.equal(note.className,'creator-help');
  reply=()=>({...page([]),skipped:skipped.slice(0,1)});
  byText(picker.element,'Newest items').emit('click');await tick();
  assert.match(picker.element.textContent,/No matching items/);
  assert.match(picker.element.textContent,/1 item could not be shown: media_type is invalid\./);
  reply=()=>page([artifact('a')]);
  byText(picker.element,'Newest items').emit('click');await tick();
  assert.doesNotMatch(picker.element.textContent,/could not be shown/);
  picker.dispose();
});

test('allowed families match the lower-cased bare type, so case and parameters do not hide an item',async()=>{
  const picker=createMediaPicker({documentRef,allowedFamilies:['audio','video'],onSelect(){},artifactClient:{async readMediaPage(){
    return page([artifact('a','Audio/wav'),artifact('b','audio/wav; codecs=pcm'),artifact('c','VIDEO/mp4'),
      artifact('d','image/png'),artifact('e',null),artifact('f','text/plain; charset=utf-8'),artifact('g','Audio/WAV ;x=1')]);
  }}});
  const details=picker.element.querySelector('details');details.open=true;details.emit('toggle');await tick();
  for(const shown of ['Clip 1','Clip 2','Clip 3','Clip 7'])assert.ok(byText(picker.element,shown),`${shown} is offered`);
  for(const hidden of ['Clip 4','Clip 5','Clip 6'])assert.equal(byText(picker.element,hidden),undefined,`${hidden} stays hidden`);
  picker.dispose();
});
